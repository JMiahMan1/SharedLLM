# services/gateway/llm_providers.py
import asyncio
import json
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

from services.common.backend_health import is_suspect, is_unreachable
from services.gateway import local_ai, reasoning_effort

log = logging.getLogger("gateway.providers")


class SlotBusyError(RuntimeError):
    """The local GPU slot could not be acquired within the allowed wait time."""
    pass


def _probe_timeout(total: float = 3.0) -> aiohttp.ClientTimeout:
    """A short status read whose connect phase fails on its own error type, so an
    unreachable host reads as "unreachable" (ConnectionTimeoutError), not as a slow answer."""
    return aiohttp.ClientTimeout(total=total, sock_connect=min(total * 0.8, local_ai.SETTINGS.connect_timeout))


def _with_connect_timeout(timeout: aiohttp.ClientTimeout) -> aiohttp.ClientTimeout:
    """``timeout`` with a connect limit: a powered-off box is found in seconds, while
    the read limits (a long prefill) stay as they were."""
    if timeout.sock_connect is not None or timeout.connect is not None:
        return timeout
    return aiohttp.ClientTimeout(total=timeout.total, sock_read=timeout.sock_read,
                                 sock_connect=local_ai.SETTINGS.connect_timeout)

THINKING_PATTERNS = [
    re.compile(r'<(?:think|thinking|reason|thought)>.*?(?:</(?:think|thinking|reason|thought)>|$)', re.DOTALL | re.IGNORECASE),
]


def strip_thinking_blocks(text: str) -> str:
    """Remove thinking/reasoning blocks from LLM output."""
    result = text
    for pattern in THINKING_PATTERNS:
        result = pattern.sub('', result)
    return result.strip()


def extract_thinking_and_content(text: str) -> tuple[str, str]:
    """Separate thinking blocks from clean content. Returns (thinking, clean_content)."""
    if not text:
        return ("", "")
    thinks = re.findall(r'<(?:think|thinking|reason)>([\s\S]*?)(?:</(?:think|thinking|reason)>|$)', text, flags=re.IGNORECASE)
    thinking = "\n".join(t.strip() for t in thinks if t.strip())
    content = strip_thinking_blocks(text)
    return (thinking, content)


class StreamingThinkingFilter:
    """Filters out <think>...</think> and <thinking>...</thinking> tags from a streaming token stream."""
    def __init__(self):
        self._in_think = False
        self._buf = ""

    def process_with_thinking(self, chunk: str) -> tuple[str, str]:
        if not chunk:
            return ("", "")
        self._buf += chunk
        clean_out = []
        think_out = []
        while self._buf:
            if not self._in_think:
                m = re.search(r'<(think|thinking|reason)>', self._buf, re.IGNORECASE)
                if m:
                    clean_out.append(self._buf[:m.start()])
                    self._in_think = True
                    self._buf = self._buf[m.end():]
                else:
                    partial = re.search(r'<[a-z]{0,8}$', self._buf, re.IGNORECASE)
                    if partial:
                        clean_out.append(self._buf[:partial.start()])
                        self._buf = self._buf[partial.start():]
                        break
                    else:
                        clean_out.append(self._buf)
                        self._buf = ""
                        break
            else:
                m = re.search(r'</(think|thinking|reason)>', self._buf, re.IGNORECASE)
                if m:
                    think_out.append(self._buf[:m.start()])
                    self._in_think = False
                    self._buf = self._buf[m.end():]
                else:
                    partial = re.search(r'</[a-z]{0,8}$', self._buf, re.IGNORECASE)
                    if partial:
                        think_out.append(self._buf[:partial.start()])
                        self._buf = self._buf[partial.start():]
                        break
                    else:
                        think_out.append(self._buf)
                        self._buf = ""
                        break
        return ("".join(clean_out), "".join(think_out))

    def process(self, chunk: str) -> str:
        clean, _ = self.process_with_thinking(chunk)
        return clean

    def flush(self) -> str:
        clean, _ = self.flush_both()
        return clean

    def flush_both(self) -> tuple[str, str]:
        if not self._in_think and self._buf:
            res = self._buf
            self._buf = ""
            return (res, "")
        elif self._in_think and self._buf:
            res = self._buf
            self._buf = ""
            return ("", res)
        self._buf = ""
        return ("", "")


class BaseLLMProvider(ABC):
    @abstractmethod
    async def generate(
        self,
        model: str,
        messages: list[dict[str, str]],
        options: dict[str, Any] | None = None,
        chunk_callback: Callable[[str], Awaitable[None]] | None = None
    ) -> str:
        """Standard interface for LLM generation."""
        pass


class OllamaProvider(BaseLLMProvider):
    def __init__(self, base_url: str, timeout: float | aiohttp.ClientTimeout = 180.0, slot_wait_timeout: float = 120.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = _with_connect_timeout(
            timeout if isinstance(timeout, aiohttp.ClientTimeout) else aiohttp.ClientTimeout(total=timeout)
        )
        self.slot_wait_timeout = slot_wait_timeout
        # Last provider stop reason ("length" when num_predict cut generation
        # off). Read by the agent loop so a cut-off file write is never executed.
        self.last_done_reason: str | None = None
        # The breaker probes the address chat actually uses (the llm_local_url setting).
        local_ai.LLM.set_url(self.base_url)

    async def _check_slots(self, client: aiohttp.ClientSession) -> dict | None:
        """Check slot availability via /api/ps. Returns slot info dict or None."""
        try:
            resp = await client.get(f"{self.base_url}/api/ps", timeout=_probe_timeout())
            if resp.status == 200:
                data = await resp.json()
                return data.get("slots")
        except Exception as e:
            if is_unreachable(e):
                raise
            await self._confirm_ready(e)
        return None

    async def _confirm_ready(self, exc: BaseException) -> None:
        """The proxy could not even list its models in time: ask whether its model server is there.

        The proxy answers ``/api/ps`` only after reaching llama-server, so a status
        read that times out is either a busy moment or a proxy waiting on a server
        that is gone (a GPU box rebooted without its GPU: the chat after it waited
        54 s). The breaker's readiness probe tells them apart in milliseconds; if
        the proxy says its server is unreachable, this call fails fast instead.
        """
        if not is_suspect(exc):
            return
        if not await asyncio.to_thread(local_ai.LLM.confirm, f"{type(exc).__name__} reading {self.base_url}/api/ps"):
            raise local_ai.LLM.unavailable() from exc

    async def _wait_for_model(self, client: aiohttp.ClientSession, model: str) -> bool:
        """Poll /api/ps until the target model appears in loaded models.

        Prevents 404s when the model is cold-loaded -- /api/chat returns 404
        until Ollama has finished loading the weights into VRAM.
        """
        try:
            resp = await client.get(f"{self.base_url}/api/ps", timeout=_probe_timeout())
            if resp.status != 200:
                return True
            data = await resp.json()
            loaded = data.get("models") or data.get("slots") or []
            for entry in loaded:
                if isinstance(entry, dict) and entry.get("model", "").endswith(model):
                    log.info(
                        f"[OllamaProvider] Model {model} loaded "
                        f"({entry.get('size', 0) / 1e9:.1f} GB)"
                    )
                    return True
                elif isinstance(entry, str) and entry == model:
                    log.info(f"[OllamaProvider] Model {model} loaded")
                    return True
        except Exception as e:
            if is_unreachable(e):
                raise  # the machine is off: no point "proceeding anyway"
            await self._confirm_ready(e)
        return False

    async def _wait_for_slot(self, client: aiohttp.ClientSession, model: str = "", timeout: float | None = None) -> bool:
        """Check /api/ps for an available slot and fail fast when busy.

        If /api/ps has no slot info, returns immediately (no slot mgmt).
        If /api/ps is unreachable, returns True (graceful degradation).
        If model name is provided, waits for model to be loaded first.

        Callers own retry/budget policy. Blocking here for the full slot wait
        would hide kill/preemption checks from the agent loop, so a busy slot is
        reported immediately and the caller decides when to retry.
        """
        # Wait for model to be loaded before checking slots
        if model:
            loaded = await self._wait_for_model(client, model)
            if not loaded:
                log.warning(f"[OllamaProvider] Model {model} may not be fully loaded, proceeding anyway")

        try:
            resp = await client.get(f"{self.base_url}/api/ps", timeout=_probe_timeout())
            if resp.status != 200:
                return True
            data = await resp.json()
            if "slots" not in data:
                log.debug("[OllamaProvider] No slot info in /api/ps, proceeding without wait")
                return True
            slots = data.get("slots", {})
            if slots.get("available", 0) > 0:
                return True
            log.info("[OllamaProvider] No slot available; failing fast so caller can retry")
            return False
        except Exception as e:
            if is_unreachable(e):
                raise  # the machine is off: no point "proceeding anyway"
            await self._confirm_ready(e)
            log.warning(f"[OllamaProvider] Could not check slots ({e!r}), proceeding anyway")
            return True

    async def generate(
        self,
        model: str,
        messages: list[dict[str, str]],
        options: dict[str, Any] | None = None,
        chunk_callback: Callable[[str], Awaitable[None]] | None = None
    ) -> str:
        """One model call through the local AI's breaker.

        While the machine is known to be off this raises ``BackendUnavailable`` at
        once. A call that cannot connect opens the breaker and raises the same; any
        other failure (a read timeout, an HTTP error, a provider error) is raised as
        it was, for the caller's own retry.
        """
        local_ai.LLM.check()
        try:
            result = await self._generate(model, messages, options, chunk_callback)
        except Exception as e:
            if local_ai.LLM.record_failure(e):
                raise local_ai.LLM.unavailable() from e
            raise
        local_ai.LLM.record_success()
        return result

    async def _generate(
        self,
        model: str,
        messages: list[dict[str, str]],
        options: dict[str, Any] | None = None,
        chunk_callback: Callable[[str], Awaitable[None]] | None = None
    ) -> str:
        from services.gateway.main import shared_http_client
        from services.gateway.messaging import PRIORITY_HIGH

        self.last_done_reason = None
        opts = dict(options or {})
        # reasoning_effort is a template kwarg, not an Ollama option: pop it out
        # so `options` stays exactly what the backend expects, then attach it to
        # chat_template_kwargs below.
        effort = opts.pop("reasoning_effort", None)
        # Harness routing lives in options so every caller that already passes
        # for_harness(...) can identify itself. Pop before the payload is built:
        # the backend must only see options it understands.
        harness = opts.pop("harness", None)
        budget_path = opts.pop("budget_path", "")
        speech_stream = bool(opts.pop("speech_stream", False))
        # Opt-in: a caller with a durable event log (Raven's .raven/events) asks
        # for hidden reasoning chunks even when show_thinking is false.
        capture_thinking = bool(opts.pop("capture_thinking", False))
        raw_priority = opts.pop("priority", None)
        priority_int: int | None = None
        if raw_priority is not None:
            try:
                priority_int = int(raw_priority)
            except (TypeError, ValueError):
                priority_int = None
        request_source = str(opts.pop("request_source", None) or "shared-llm/app")

        # HIGH/CRITICAL requests (voice, home control, emergency SOS) skip the
        # client-side /api/ps sleep-poll and enter Alpaca's priority-FIFO queue
        # directly so they jump ahead of queued normal/low/trainer/coding traffic.
        # Per-call slot_wait_timeout: pop BEFORE _wait_for_slot so it is not
        # forwarded to the backend in ``options``.
        slot_wait_timeout = opts.pop("slot_wait_timeout", None)
        # A caller with a durable queue (scheduled reports, a background AI
        # assist) sets queue_timeout: let Alpaca hold the request for its whole
        # queue window instead of failing fast on the /api/ps probe. The probe
        # says "no slot" even when Alpaca can queue the request.
        raw_queue_timeout = opts.pop("queue_timeout", None)
        queue_timeout: float | None = None
        if raw_queue_timeout is not None:
            try:
                queue_timeout = float(raw_queue_timeout)
            except (TypeError, ValueError):
                queue_timeout = None
            if queue_timeout is not None and queue_timeout <= 0:
                queue_timeout = None

        if (priority_int is None or priority_int < PRIORITY_HIGH) and not queue_timeout:
            async with shared_http_client() as slot_client:
                effective_timeout = slot_wait_timeout if slot_wait_timeout is not None else self.slot_wait_timeout
                if not await self._wait_for_slot(slot_client, model=model, timeout=slot_wait_timeout):
                    raise SlotBusyError(f"No slots available within {effective_timeout}s")

        show_thinking = opts.get("show_thinking", False)
        harness_thinks = reasoning_effort.harness_thinks(
            harness,
            speech_stream=speech_stream,
            budget_path=budget_path,
        )

        payload = {
            "model": model,
            "messages": messages,
            "stream": chunk_callback is not None,  # Only stream when caller expects chunks
            "options": opts
        }
        reasoning_effort.attach_chat_template_effort(payload, effort)
        # Let Alpaca's shared slot queue absorb the wait instead of failing fast
        # when every slot is busy (background report runs set this explicitly).
        if queue_timeout:
            payload["queue_timeout"] = queue_timeout
        # Time in the line is not time the model needs: both are allowed.
        timeout = self.timeout
        if queue_timeout and timeout.total is not None:
            timeout = aiohttp.ClientTimeout(
                total=timeout.total + queue_timeout, connect=timeout.connect, sock_connect=timeout.sock_connect,
                sock_read=timeout.sock_read + queue_timeout if timeout.sock_read is not None else None,
            )
        if harness_thinks:
            # The harness opted into reasoning. show_thinking only decides
            # whether that reasoning is shown to the user, never whether the
            # model is allowed to produce it.
            payload["think"] = True
            payload["enable_thinking"] = True
            opts["think"] = True
            opts["enable_thinking"] = True
        elif not show_thinking:
            payload["think"] = False
            payload["enable_thinking"] = False
            opts["think"] = False
            opts["enable_thinking"] = False

        headers = {"X-Request-Source": request_source}
        if priority_int is not None:
            headers["X-Priority"] = str(priority_int)

        full_content = ""
        async with shared_http_client() as client:
            log.info(f"[OllamaProvider] Calling {self.base_url}/api/chat for model {model}")
            if not chunk_callback:
                resp = await client.post(f"{self.base_url}/api/chat", json=payload, headers=headers, timeout=timeout)
                if resp.status >= 400:
                    raw_text = await resp.text()
                    raise RuntimeError(f"Ollama HTTP {resp.status}: {raw_text}")
                resp.raise_for_status()

                # Harden: Strip keep-alive spaces and handle potential multi-line/streamed JSON
                raw_text = (await resp.text()).strip()
                if not raw_text:
                    return ""

                # If the response contains multiple JSON objects (NDJSON), take the last one or merge
                if "\n" in raw_text:
                    lines = [line.strip() for line in raw_text.split("\n") if line.strip()]
                    content = ""
                    for line in lines:
                        try:
                            data = json.loads(line)
                            if "error" in data:
                                content += f" [PROVIDER ERROR: {data['error']}] "
                            msg = data.get("message", {})
                            chunk = msg.get("content") or ""
                            content += chunk
                            if data.get("done_reason"):
                                self.last_done_reason = data.get("done_reason")
                            if data.get("done"):
                                break
                        except json.JSONDecodeError:
                            continue
                    # Content must NEVER contain thinking blocks
                    content = strip_thinking_blocks(content)
                    return content

                try:
                    data = json.loads(raw_text)
                    if "error" in data:
                        return f" [PROVIDER ERROR: {data['error']}] "
                    self.last_done_reason = data.get("done_reason")
                    msg = data.get("message", {})
                    content = msg.get("content") or ""
                    # Content must NEVER contain thinking blocks
                    content = strip_thinking_blocks(content)
                    return content
                except json.JSONDecodeError as e:
                    log.error(f"[OllamaProvider] Failed to parse JSON: {raw_text[:100]}... Error: {e}")
                    return ""

            # Streaming
            async with client.post(f"{self.base_url}/api/chat", json=payload, headers=headers, timeout=timeout) as response:
                if response.status >= 400:
                    await response.read()
                    raise RuntimeError(f"Ollama stream HTTP {response.status}: {await response.text()}")
                response.raise_for_status()
                # Ollama streams newline-delimited JSON (NDJSON). iter_any() yields
                # arbitrary byte chunks that may contain MULTIPLE JSON objects (or a
                # partial one) per read. Buffer across reads and parse per complete
                # line, otherwise json.loads() throws "Extra data" and silently drops
                # tokens -> garbled/truncated tool-call JSON (real mission failure).
                buffer = ""
                stream_done = False
                think_filter = StreamingThinkingFilter()
                async for chunk in response.content.iter_any():
                    buffer += chunk.decode("utf-8", errors="replace")
                    while "\n" in buffer:
                        raw_line, buffer = buffer.split("\n", 1)
                        clean_line = raw_line.strip()
                        if not clean_line:
                            continue
                        try:
                            chunk_json = json.loads(clean_line)
                            if "error" in chunk_json:
                                raise RuntimeError(f"Provider error: {chunk_json['error']}")
                            msg = chunk_json.get("message", {})
                            piece = msg.get("content") or ""
                            thinking_piece = msg.get("thinking") or ""

                            clean_piece, think_from_piece = think_filter.process_with_thinking(piece)
                            full_thinking = thinking_piece or think_from_piece

                            if (show_thinking or capture_thinking) and full_thinking and chunk_callback:
                                await chunk_callback({"type": "thinking", "text": full_thinking})

                            if clean_piece:
                                full_content += clean_piece
                                if chunk_callback:
                                    await chunk_callback({"type": "content", "text": clean_piece})

                            if chunk_json.get("done_reason"):
                                self.last_done_reason = chunk_json.get("done_reason")
                            if chunk_json.get("done"):
                                stream_done = True
                                break
                        except RuntimeError:
                            raise  # Let provider errors propagate to AgentLoop retry logic
                        except Exception as e:
                            log.error(f"Error parsing streaming chunk: {e} | Raw line: {clean_line!r}")
                    if stream_done:
                        break
                # Flush any trailing complete object left without a newline terminator.
                tail = buffer.strip()
                if tail and not stream_done:
                    try:
                        chunk_json = json.loads(tail)
                        if chunk_json.get("done_reason"):
                            self.last_done_reason = chunk_json.get("done_reason")
                        msg = chunk_json.get("message", {})
                        piece = msg.get("content") or ""
                        thinking_piece = msg.get("thinking") or ""
                        clean_piece, think_from_piece = think_filter.process_with_thinking(piece)
                        full_thinking = thinking_piece or think_from_piece
                        if (show_thinking or capture_thinking) and full_thinking and chunk_callback:
                            await chunk_callback({"type": "thinking", "text": full_thinking})
                        if clean_piece:
                            full_content += clean_piece
                            if chunk_callback:
                                await chunk_callback({"type": "content", "text": clean_piece})
                    except Exception as e:
                        log.error(f"Error parsing trailing streaming chunk: {e} | Raw: {tail!r}")

                tail_clean, tail_think = think_filter.flush_both()
                if (show_thinking or capture_thinking) and tail_think and chunk_callback:
                    await chunk_callback({"type": "thinking", "text": tail_think})
                if tail_clean:
                    full_content += tail_clean
                    if chunk_callback:
                        await chunk_callback({"type": "content", "text": tail_clean})
        # Content returned must NEVER contain thinking blocks
        full_content = strip_thinking_blocks(full_content)
        return full_content.strip()


# Default chat-completions endpoints for every supported cloud provider.
# A custom llm_cloud_url overrides these, but selecting a provider from this
# table means switching providers "just works" without editing the URL.
CLOUD_PROVIDER_DEFAULT_URLS: dict[str, str] = {
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "openai": "https://api.openai.com/v1/chat/completions",
    "cline_pass": "https://api.cline.bot/api/v1/chat/completions",
}


class OpenAICompatibleProvider(BaseLLMProvider):
    """Generic OpenAI-compatible chat-completions client.

    Backs OpenRouter, OpenAI, ClinePass and any other endpoint that speaks
    the /v1/chat/completions contract. Provider-specific headers (e.g. the
    OpenRouter HTTP-Referer attribution) are only added when provider_name
    matches.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://openrouter.ai/api/v1/chat/completions",
        provider_name: str = "openrouter",
        timeout: float | aiohttp.ClientTimeout = 120.0,
    ):
        self.api_key = api_key
        self.base_url = base_url
        self.provider_name = provider_name
        self.timeout = timeout if isinstance(timeout, aiohttp.ClientTimeout) else aiohttp.ClientTimeout(total=timeout)
        # OpenAI-compatible stop signal ("length" when the output limit was hit).
        self.last_finish_reason: str | None = None

    @staticmethod
    def _unwrap_envelope(data: Any) -> Any:
        """Unwrap a {"data": {...}} completion envelope.

        ClinePass returns non-streaming completions nested one level deep
        ({"data": {"choices": [...]}}) instead of the flat OpenAI shape, while
        its streaming SSE is flat. Unwrap the envelope so both parse alike.
        """
        if isinstance(data, dict) and "choices" not in data:
            inner = data.get("data")
            if isinstance(inner, dict) and "choices" in inner:
                return inner
        return data

    async def generate(
        self,
        model: str,
        messages: list[dict[str, str]],
        options: dict[str, Any] | None = None,
        chunk_callback: Callable[[str], Awaitable[None]] | None = None
    ) -> str:
        from services.gateway.main import shared_http_client

        options = dict(options or {})
        harness = options.pop("harness", None)
        budget_path = options.pop("budget_path", "")
        speech_stream = bool(options.pop("speech_stream", False))
        capture_thinking = bool(options.pop("capture_thinking", False))
        harness_thinks = reasoning_effort.harness_thinks(
            harness,
            speech_stream=speech_stream,
            budget_path=budget_path,
        )
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        # OpenRouter asks for attribution headers; other providers ignore them.
        if self.provider_name == "openrouter":
            headers["HTTP-Referer"] = "https://github.com/jmiahman1/sharedllm"
        payload = {
            "model": model,
            "messages": messages,
            "temperature": options.get("temperature", 0.7) if options else 0.7,
            "stream": bool(chunk_callback)
        }
        # Forward enable_thinking if set; it disables qwen3-style extended reasoning.
        # A harness configured to think wins over a caller-supplied False.
        if harness_thinks:
            payload["enable_thinking"] = True
        elif "enable_thinking" in options:
            payload["enable_thinking"] = options["enable_thinking"]

        self.last_finish_reason = None
        full_content = ""
        async with shared_http_client() as client:
            log.info(f"[{self.provider_name}] Calling {self.base_url} for model {model}")
            if not chunk_callback:
                resp = await client.post(self.base_url, json=payload, headers=headers, timeout=self.timeout)
                if resp.status >= 400:
                    raw_text = await resp.text()
                    raise RuntimeError(f"{self.provider_name} HTTP {resp.status}: {raw_text}")
                resp.raise_for_status()
                data = self._unwrap_envelope(await resp.json())
                choices = data.get("choices") or []
                if choices and isinstance(choices[0], dict):
                    self.last_finish_reason = choices[0].get("finish_reason")
                msg = (choices[0].get("message") or {}) if choices and isinstance(choices[0], dict) else {}
                content = strip_thinking_blocks(msg.get("content") or "")
                reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
                # Return only the visible content; fall back to reasoning if model
                # put its entire answer in the thinking block (some model configs do this)
                return content if content.strip() else reasoning

            # Streaming: reasoning_content is internal thinking, do NOT stream it
            # to chunk_callback. Accumulate separately as a fallback only.
            full_content = ""
            full_reasoning = ""
            async with client.post(self.base_url, json=payload, headers=headers, timeout=self.timeout) as response:
                if response.status >= 400:
                    err_text = await response.text()
                    raise RuntimeError(f"{self.provider_name} stream HTTP {response.status}: {err_text}")
                response.raise_for_status()
                # SSE frames arrive as arbitrary byte chunks, so one read can carry
                # several "data: ..." lines (or a partial one). Buffer and split on
                # newlines; treating each read as a single line dropped every event
                # after the first, which broke ClinePass streaming.
                buffer = ""
                done = False
                async for chunk in response.content.iter_any():
                    if done:
                        break
                    buffer += chunk.decode("utf-8", errors="ignore")
                    while "\n" in buffer:
                        raw_line, buffer = buffer.split("\n", 1)
                        line = raw_line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[len("data:"):].strip()
                        if data_str == "[DONE]":
                            done = True
                            break
                        try:
                            chunk_json = self._unwrap_envelope(json.loads(data_str))
                            choices = chunk_json.get("choices") or []
                            if not choices or not isinstance(choices[0], dict):
                                continue
                            finish_reason = choices[0].get("finish_reason")
                            if finish_reason:
                                self.last_finish_reason = finish_reason
                            delta = choices[0].get("delta") or {}
                            content = delta.get("content") or ""
                            reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""

                            if reasoning:
                                full_reasoning += reasoning
                                # Hidden reasoning is never shown to the user, but
                                # a caller with a durable log may capture it.
                                if capture_thinking and chunk_callback:
                                    await chunk_callback({"type": "thinking", "text": reasoning})

                            if content:
                                full_content += content
                                await chunk_callback(content)
                        except Exception as e:
                            log.error(f"Error parsing streaming chunk: {e}")

            # If the model never emitted content (thinking-only response), fall back
            # to the accumulated reasoning so the AgentLoop can still extract a JSON action.
            if not full_content.strip() and full_reasoning.strip():
                log.warning(f"[{self.provider_name}] No content chunks received; falling back to reasoning_content")
                return full_reasoning
            return full_content


# Context window used for a cloud provider when no per-provider override is set.
# ClinePass serves 128K-context models, so a mission on it gets the full window
# instead of the local model's conservative VRAM cap.
CLOUD_PROVIDER_DEFAULT_CTX: dict[str, int] = {
    "openrouter": 131072,
    "openai": 128000,
    "cline_pass": 131072,
}
DEFAULT_CLOUD_CTX = 131072


def _provider_timeout(settings: dict[str, Any]) -> float:
    """The inference timeout from settings, in seconds."""
    timeout_raw = settings.get("ollama_timeout", "600")
    try:
        return float(timeout_raw)
    except (ValueError, TypeError):
        return 600.0


def _cloud_base_url(settings: dict[str, Any], provider_name: str) -> str:
    """Endpoint for a cloud provider.

    A custom ``llm_cloud_url`` belongs to the *active* provider only. A mission
    running on some other provider must not inherit it (that would send a
    ClinePass key to an OpenRouter URL, or vice versa), so it uses its canonical
    endpoint instead.
    """
    configured_url = str(settings.get("llm_cloud_url", "") or "").strip()
    active_provider = settings.get("active_llm_provider", "ollama")
    if (
        provider_name == active_provider
        and configured_url
        and configured_url not in CLOUD_PROVIDER_DEFAULT_URLS.values()
    ):
        return configured_url
    return CLOUD_PROVIDER_DEFAULT_URLS[provider_name]


def api_key_for_provider(settings: dict[str, Any], provider_name: str) -> str:
    """API key for a cloud provider, in documented order.

    A provider-specific key (``llm_cloud_api_key_<provider>``) always wins. The
    shared ``llm_cloud_api_key`` is only used when that provider is the
    household's active one, so a mission cannot accidentally bill/use another
    provider's key. Never logs or returns the key anywhere else.
    """
    per_provider = str(settings.get(f"llm_cloud_api_key_{provider_name}", "") or "").strip()
    if per_provider:
        return per_provider
    if settings.get("active_llm_provider", "ollama") == provider_name:
        return str(settings.get("llm_cloud_api_key", "") or "").strip()
    return ""


def cloud_max_ctx(settings: dict[str, Any], provider_name: str) -> int:
    """Context window for a cloud provider, overridable per provider."""
    raw = str(settings.get(f"llm_cloud_max_ctx_{provider_name}", "") or "").strip()
    if raw:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            return value
    return CLOUD_PROVIDER_DEFAULT_CTX.get(provider_name, DEFAULT_CLOUD_CTX)


def _ollama_provider(settings: dict[str, Any]) -> OllamaProvider:
    local_url = settings.get("llm_local_url", "")
    if not local_url:
        raise RuntimeError("Ollama URL not configured in Identity settings. Set llm_local_url in Identity settings.")
    return OllamaProvider(
        base_url=local_url,
        timeout=_provider_timeout(settings),
    )


async def get_provider(settings: dict[str, Any]) -> BaseLLMProvider:
    """Instantiates the correct provider based on settings."""
    active_provider = settings.get("active_llm_provider", "ollama")
    if active_provider in CLOUD_PROVIDER_DEFAULT_URLS:
        return OpenAICompatibleProvider(
            api_key=settings.get("llm_cloud_api_key", ""),
            base_url=_cloud_base_url(settings, active_provider),
            provider_name=active_provider,
            timeout=_provider_timeout(settings),
        )
    return _ollama_provider(settings)


async def get_mission_provider(settings: dict[str, Any], provider_name: str) -> BaseLLMProvider:
    """Build the provider for ONE mission, without touching global routing.

    ``provider_name`` comes from the mission row. ``"ollama"`` (or empty) means
    the local model; any cloud provider in :data:`CLOUD_PROVIDER_DEFAULT_URLS`
    goes straight from the gateway to that provider. Raises ``RuntimeError``
    with an actionable (key-free) message when the provider cannot be built.
    """
    name = str(provider_name or "ollama").strip().lower()
    if name == "ollama":
        return _ollama_provider(settings)
    if name not in CLOUD_PROVIDER_DEFAULT_URLS:
        raise RuntimeError(
            f"Unknown mission provider '{name}'. Choose 'ollama' or one of: "
            + ", ".join(CLOUD_PROVIDER_DEFAULT_URLS)
        )
    api_key = api_key_for_provider(settings, name)
    if not api_key:
        hint = f"llm_cloud_api_key_{name}"
        if settings.get("active_llm_provider", "ollama") == name:
            hint += " (or llm_cloud_api_key, since it is the active provider)"
        raise RuntimeError(
            f"No API key configured for mission provider '{name}'. Set {hint} in Identity settings."
        )
    return OpenAICompatibleProvider(
        api_key=api_key,
        base_url=_cloud_base_url(settings, name),
        provider_name=name,
        timeout=_provider_timeout(settings),
    )


# Backwards-compatible alias: the cloud client began life as the OpenRouter
# provider and existing callers/tests import it under that name.
OpenRouterProvider = OpenAICompatibleProvider

