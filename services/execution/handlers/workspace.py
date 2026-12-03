# services/execution/handlers/workspace.py
import asyncio
import contextlib
import difflib
import json
import logging
import os
import re
import shlex
import shutil
import tempfile
import traceback

from fastapi import HTTPException

from services.common.proc import run_process
from services.config import INTERNAL_SECRET, WORKSPACE_ROOT, WORKSPACE_RUNTIME_SVC_URL
from services.execution import edit_checks
from services.execution.document_text import is_text_file
from services.execution.schemas import (
    ExecutionResult,
    MultiFileEditRequest,
    WorkspaceBrowseRequest,
    WorkspaceFilePatchRequest,
    WorkspaceFileReadRequest,
    WorkspaceFileWriteRequest,
    WorkspaceListRequest,
    WorkspaceSearchRequest,
    WorkspaceShellRequest,
)
from services.shared.media_validation import MEDIA_EXTS, validate_media_bytes

log = logging.getLogger("execution.workspace")
MAX_MEDIA_VALIDATION_BYTES = 64 * 1024 * 1024
READ_ONLY_SHELL_COMMANDS = {
    # File reading / listing
    "cat", "find", "head", "ls", "pwd", "rg", "sed", "tail", "wc", "grep", "du", "stat", "file",
    # System info
    "uptime", "whoami", "id", "hostname", "date", "echo", "printenv",
    # Text processing
    "sort", "uniq", "tr", "cut", "awk", "xxd",
    # Shell builtins
    "env", "true", "false", "yes", "seq", "printf",
    # Location/lookup
    "which", "whereis", "type", "command",
    # Math / checksum
    "bc", "expr", "md5sum", "sha256sum",
    # Disk / process info
    "df", "free", "uname", "ps", "top", "dmesg",
}
CODE_EDITING_SHELL_COMMANDS = {
    # File creation / manipulation (agents need these for code editing)
    "touch", "mkdir", "rm", "mv", "cp", "tee", "cat",
    # Permission / ownership
    "chmod", "chown",
    # Script execution
    "bash", "sh", "zsh",
    # External content
    "curl", "wget", "pip", "npm", "apt", "apt-get", "yum", "dnf", "pacman",
    # Additional file utilities
    "ln", "xargs",
}
VERIFICATION_SHELL_COMMANDS = {
    "black", "eslint", "flake8", "pytest", "python", "python3", "git", "gh", "esphome", "yamllint"
}
# Truly dangerous system-level commands; never allowed regardless of context
SYSTEM_BLOCKLIST_COMMANDS = {
    "sudo", "su", "dd", "mkfs", "mount", "umount",
    "reboot", "shutdown", "poweroff", "halt",
    "insmod", "modprobe", "rmmod", "modinfo",
    "iptables", "ip6tables", "ufw", "firewall-cmd",
    "fdisk", "parted", "losetup",
}


def _identity_secrets_to_env(user_ctx) -> dict[str, str]:
    """The user's own integration credentials as environment variables.

    One implementation, shared with the workspace runtime's terminal:
    ``services.workspace_sandbox.user_credential_env``. Secrets come only from
    the Identity service (``user_context``), never ``.env``/``os.environ``.
    """
    from services.workspace_sandbox import user_credential_env

    return user_credential_env(user_ctx)


def build_sandbox_env(user_ctx, ws_env_overrides) -> dict[str, str]:
    """Merge Identity integration secrets (defaults) with a workspace's own
    per-workspace env/secret overrides. The workspace layer wins; a ``None``
    value in the override map clears the inherited default.
    """
    merged = _identity_secrets_to_env(user_ctx)
    if isinstance(ws_env_overrides, dict):
        for k, v in ws_env_overrides.items():
            key = str(k)
            if v is None:
                merged.pop(key, None)
            else:
                merged[key] = str(v)
    return merged


async def _bind_workspace_repo(workspace_id: str | None, repo_url: str | None) -> None:
    """Best-effort: bind a repo_url to an (initially unbound) workspace after a
    successful first push, so the per-workspace push-scope guardrail becomes
    effective for subsequent pushes. Supports the create-repo-then-push flow
    where the workspace has no designated repo until the first push succeeds.
    """
    if not workspace_id or not repo_url:
        return
    try:
        import aiohttp
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as client:
            await client.patch(
                f"{WORKSPACE_RUNTIME_SVC_URL}/workspaces/{workspace_id}",
                json={"repo_url": repo_url},
                headers={"X-Internal-Secret": INTERNAL_SECRET},
            )
    except Exception as e:  # pragma: no cover - best effort
        log.debug(f"[bind repo] failed for {workspace_id}: {e}")

def _ok(message: str, detail: dict | None = None) -> ExecutionResult:
    return ExecutionResult(status="SUCCESS", message=message, service="workspace", detail=detail)

def _fail(message: str, detail: dict | None = None) -> ExecutionResult:
    return ExecutionResult(status="FAILURE", message=message, service="workspace", detail=detail)

def _error(message: str, detail: dict | None = None) -> ExecutionResult:
    return ExecutionResult(status="ERROR", message=message, service="workspace", detail=detail)


_PY_MODULE_RE = re.compile(r"No module named ['\"]([^'\"]+)['\"]")
_NODE_MODULE_RE = re.compile(r"Cannot find module ['\"]([^'\"]+)['\"]")
#: A missing command is claimed only when the shell itself says so: an anchored
#: "command not found" diagnostic (bash/zsh/dash/sh), never a free "not found"
#: in a program's own error text such as git's "Remote branch X not found".
_MISSING_COMMAND_RE = re.compile(
    r"^(?:/bin/)?(?:ba|z|da)?sh: (?:line \d+: |\d+: )?(?P<shell_command>\S+): (?:command )?not found$"
    r"|^(?P<bare_command>\S+): command not found$"
    r"|^(?:ba|z|da)?sh: command not found: (?P<zsh_command>\S+)$",
    re.MULTILINE,
)


def _missing_command(output: str) -> str | None:
    match = _MISSING_COMMAND_RE.search(output)
    return next((group for group in match.groups() if group), None) if match else None


def dependency_install_hint(stdout: str, stderr: str, rc: int | None = None) -> str:
    """Name the install command when a failure is a missing dependency.

    Raven used to learn that a package was missing only by failing the same
    command again. The hint reacts to the errors Python, Node and a shell
    actually emit: a missing command needs exit code 127 or an anchored shell
    diagnostic, so an ordinary error mentioning "not found" (a missing git
    branch, for instance) never turns into a false install hint.
    """
    output = f"{stdout or ''}\n{stderr or ''}"
    match = _PY_MODULE_RE.search(output)
    if match:
        package = match.group(1).split(".")[0]
        return f"Missing Python package '{package}'. Install it with `pip install {package}` and run the command again."
    match = _NODE_MODULE_RE.search(output)
    if match:
        package = match.group(1)
        return f"Missing Node package '{package}'. Install it with `npm install {package}` and run the command again."
    command = _missing_command(output)
    if command:
        return f"The command '{command}' is not installed in the sandbox. Install it with the workspace's package manager before retrying."
    if rc == 127:
        return "A required command is not installed in the sandbox. Install it with the workspace's package manager before retrying."
    return ""


def _stderr_tail(stderr: str, *, max_lines: int = 3, max_chars: int = 300) -> str:
    """The last few non-empty stderr lines, trimmed and short for the headline."""
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    return "\n".join(lines[-max_lines:])[-max_chars:]


def _shell_failure_message(rc: int, stdout: str, stderr: str) -> tuple[str, str]:
    """Failure headline: the real stderr cause first, the install hint second."""
    hint = dependency_install_hint(stdout, stderr, rc)
    message = f"Command failed with exit code {rc}"
    tail = _stderr_tail(stderr)
    if tail:
        message = f"{message}: {tail}"
    if hint:
        message = f"{message}. {hint}"
    return message, hint


#: Search tools that document exit status 1 as "no matches" (2 is a real error).
_NO_MATCH_SEARCH_COMMANDS = {"grep", "egrep", "fgrep", "rg", "ag"}


def _last_stage_is_search(command: str) -> bool:
    """True when the command's final stage is a grep-style search tool.

    A shell reports the status of the last stage of a pipeline or chain, so
    `rg foo | head -5` is not a search result while `cd /w && rg foo` is.
    Tokenize with the same shlex parsing the handler uses for its guardrails:
    separators inside quoted arguments are then not mistaken for boundaries.
    """
    try:
        parts = shlex.split(command)
    except ValueError:
        return False
    boundary = -1
    for i, part in enumerate(parts):
        if part in {"|", "|&", "||", "&&", ";"}:
            boundary = i
    parts = parts[boundary + 1:]
    if not parts:
        return False
    if parts[0] == "git":
        return len(parts) > 1 and parts[1] == "grep"
    return parts[0] in _NO_MATCH_SEARCH_COMMANDS


async def _resolve_workspace_info(workspace_id: str | None, user_context: dict | None = None) -> tuple[str, dict]:
    """Resolves workspace path and details from workspace_runtime service.

    We do NOT silently fall back to ``WORKSPACE_ROOT`` (the Default Workspace)
    when resolution fails or no ``workspace_id`` is supplied; that would route a
    project's file/shell operations into the shared maintenance workspace and
    confuse the agent. We fail loudly instead so a valid ``workspace_id`` is used.
    """
    import aiohttp
    if not workspace_id:
        try:
            rag_user = user_context.get("user") if isinstance(user_context, dict) else (getattr(user_context, "user", None) or "default")
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3.0)) as client, client.get(
                f"{WORKSPACE_RUNTIME_SVC_URL}/workspaces",
                params={"rag_user": rag_user},
                headers={"X-Internal-Secret": INTERNAL_SECRET}
            ) as ws_resp:
                if ws_resp.status == 200:
                    data = await ws_resp.json()
                    wspaces = data.get("workspaces", [])
                    if wspaces:
                        user_ws = next((w for w in wspaces if w.get("scope") == "user"), wspaces[0])
                        workspace_id = user_ws.get("id")
        except Exception:
            pass

    if not workspace_id:
        raise HTTPException(
            status_code=400,
            detail=(
                "No workspace_id provided. Workspace-scoped tools require a valid "
                "workspace_id from WorkspaceCreateRequest; operations are NOT routed "
                "to the Default Workspace."
            ),
        )

    workspace_details: dict = {}
    last_err: str | None = None
    # The workspace_runtime /workspace/resolve call can momentarily return
    # non-200 (e.g. a 404/502 during a concurrent metadata write or a
    # just-created workspace that hasn't been read back yet). A single miss
    # must NOT stall an autonomous Raven mission, so retry a couple of
    # times with a short backoff before treating it as a hard failure.
    for _attempt in range(3):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as client:
                user_ctx = user_context or {"user": "system", "is_admin": True}
                if hasattr(user_ctx, "model_dump"):
                    user_ctx = user_ctx.model_dump()
                elif hasattr(user_ctx, "dict"):
                    user_ctx = user_ctx.dict()
                async with client.post(
                    f"{WORKSPACE_RUNTIME_SVC_URL}/workspace/resolve",
                    json={"workspace_id": workspace_id, "user_context": user_ctx},
                    headers={"X-Internal-Secret": INTERNAL_SECRET}
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        if data.get("status") == "SUCCESS":
                            workspace_details = data.get("workspace", {})
                            resolved_path = str(workspace_details.get("resolved_path") or WORKSPACE_ROOT)
                            return resolved_path, workspace_details
                    try:
                        err_detail = (await resp.json()).get("detail", await resp.text())
                    except Exception:
                        err_detail = await resp.text()
                    last_err = f"{resp.status}: {err_detail}"
                    # Only retry on transient server/resolve misses, not
                    # permanent client errors (400/404 for a truly unknown ws).
                    if resp.status in (404, 502, 503, 504):
                        await asyncio.sleep(1.0 * (_attempt + 1))
                        continue
                    raise HTTPException(status_code=resp.status, detail=err_detail)
            break
        except HTTPException:
            raise
        except Exception as e:
            last_err = str(e)
            await asyncio.sleep(1.0 * (_attempt + 1))
    raise HTTPException(
        status_code=502,
        detail=f"Failed to resolve workspace '{workspace_id}': {last_err}",
    )


def _strip_workspace_path_prefix(relative_path: str, workspace: dict | None) -> str:
    """Normalize a model-supplied path that duplicates the workspace path.

    Mirrors the helper in workspace_runtime: if the agent copies ``local_path``
    / ``resolved_path`` (e.g. 'users/default/<id>/main.py') into a ``cwd`` or
    ``relative_path``, strip the redundant prefix so it resolves correctly.
    """
    if not relative_path or not workspace:
        return relative_path
    norm = os.path.normpath(str(relative_path)).replace("\\", "/").strip()
    if norm in (".", "/"):
        return ""
    for key in ("resolved_path", "local_path"):
        base = workspace.get(key)
        if not base:
            continue
        base_norm = os.path.normpath(str(base)).replace("\\", "/").strip()
        if not base_norm or base_norm in (".", "/"):
            continue
        if norm == base_norm:
            return ""
        if norm.startswith(base_norm + "/"):
            return norm[len(base_norm) + 1:].strip("/")
    return relative_path

def _require_capability(workspace: dict, capability: str):
    identity = workspace.get("resolved_identity") or {}
    if identity.get("is_admin"):
        return
    capabilities = workspace.get("capabilities")
    if capabilities is None:
        return
    if capability not in capabilities:
        raise HTTPException(
            status_code=403,
            detail=f"Workspace '{workspace.get('id')}' does not allow capability '{capability}'"
        )

def resolve_safe_path(path: str, workspace_root: str | None = None) -> str:
    """Ensure the path stays within workspace_root."""
    actual_root = workspace_root or WORKSPACE_ROOT or "/workspace"
    workspace_root_abs = os.path.realpath(actual_root)

    # If the path is already an absolute path inside the workspace root (agents often
    # write to the exact resolved_path they were told), use it directly.
    cand = os.path.realpath(path)
    if cand == workspace_root_abs or cand.startswith(workspace_root_abs + os.sep):
        return cand

    # Otherwise treat the path as relative to the workspace root.
    rel_path = path.lstrip("/")
    # Drop a redundant leading "workspace" (or workspace-root basename) segment that
    # agents sometimes prepend, e.g. "/workspace/game.py" when the real root is
    # "/workspaces/<repo>". This keeps relative paths landing at the workspace root.
    parts = rel_path.split("/")
    if len(parts) > 1 and parts[0] in ("workspace", os.path.basename(actual_root.rstrip("/"))):
        parts = parts[1:]
        rel_path = "/".join(parts)
    # Resolve symlinks and '..' segments before the containment check; a plain
    # join leaves '../outside' unnormalized, which slips past a startswith test.
    abs_path = os.path.realpath(os.path.join(workspace_root_abs, rel_path))
    if abs_path != workspace_root_abs and not abs_path.startswith(workspace_root_abs + os.sep):
        raise ValueError(f"Path traversal detected: {path}")
    return abs_path

async def _run_command_async(
    cmd: list[str] | str,
    cwd: str | None = None,
    timeout: float = 30.0,
    shell: bool = False,
    env: dict | None = None
) -> tuple[int, str, str]:
    """Runs a subprocess asynchronously using asyncio to prevent blocking the event loop."""
    try:
        ret_code, out, err = await run_process(cmd, cwd=cwd, env=env, shell=shell, timeout=timeout)
        if ret_code is None:
            raise TimeoutError(f"Command timed out after {timeout} seconds")
        return ret_code, out, err
    except FileNotFoundError as e:
        return -1, "", f"Executable or directory not found: {e}"


async def _sandbox_run(
    workspace_id: str | None,
    host_path: str | None,
    cmd: list[str] | str,
    cwd: str | None = None,
    timeout: float = 30.0,
    shell: bool = False,
    env: dict | None = None,
) -> tuple[int, str, str]:
    """Run a workspace command inside its dedicated sandbox container.

    This is the containment boundary: instead of executing on the host (or in
    the shared execution container), the command runs in the per-workspace
    Docker container built by ``services.workspace_sandbox``; only the
    workspace directory is mounted, it runs as a non-root user on a private
    network with resource limits. Falls back to a plain host subprocess only
    when no resolvable workspace is available (legacy/Default-workspace paths).
    """
    if not workspace_id or not host_path:
        return await _run_command_async(cmd, cwd=cwd, timeout=timeout, shell=shell, env=env)
    from services.workspace_sandbox import run_workspace_cmd

    res = await run_workspace_cmd(workspace_id, host_path, cmd, cwd=cwd, timeout=timeout, shell=shell, env=env)
    return res["returncode"], res["stdout"], res["stderr"]


_SOURCE_DIR = ".sources"
_SOURCE_INDEX_PATH = f"{_SOURCE_DIR}/index.json"
_INCOMPLETE_SOURCE_NOTE = (
    " | this saved source is INCOMPLETE: it was cut when it was fetched "
    "and the rest was never saved. Fetch its URL again with WebReadRequest "
    "(the URL is in .sources/index.json) to save the full file; "
    "re-reading this file will not show more."
)


def _normalized_source_path(value: object) -> str:
    text = str(value or "").replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    marker = f"{_SOURCE_DIR}/"
    index = text.rfind(marker)
    if index > 0:
        text = text[index:]
    return os.path.normpath(text)


def _incomplete_source(ws_root: str, path: object) -> bool:
    """True when the source index marks this saved file as a partial fetch.

    Completeness comes from the index written when the source was fetched, not
    from any marker text inside the file. A missing entry or missing field says
    nothing, so it is never guessed to be incomplete.
    """
    target = _normalized_source_path(path)
    prefix = _normalized_source_path(_SOURCE_DIR) + os.sep
    if not target.startswith(prefix):
        return False
    try:
        with open(os.path.join(ws_root, _SOURCE_INDEX_PATH), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(data, dict):
        return False
    sources = data.get("sources", data)
    if isinstance(sources, dict):
        records: object = sources.values()
    elif isinstance(sources, list):
        records = sources
    else:
        return False
    for record in records:
        if not isinstance(record, dict) or "complete" not in record:
            continue
        if _normalized_source_path(record.get("file")) != target:
            continue
        return not bool(record.get("complete"))
    return False


def _read_end_notes(msg: str, *, end: int, total_lines: int, incomplete_source: bool) -> str:
    if total_lines and end >= total_lines:
        msg += f" | end of file: line {total_lines} is the last line; there is nothing more to read"
    if incomplete_source:
        msg += _INCOMPLETE_SOURCE_NOTE
    return msg


async def handle_workspace_read(req: WorkspaceFileReadRequest) -> ExecutionResult:
    try:
        workspace_id = getattr(req, "workspace_id", None)
        user_ctx = getattr(req, "user_context", None)
        ws_root, ws_details = await _resolve_workspace_info(workspace_id, user_ctx)
        if ws_details:
            _require_capability(ws_details, "read")

        abs_path = resolve_safe_path(req.path, ws_root)
        if not os.path.exists(abs_path):
            return _fail_with_discovery(req.path, f"File not found: {req.path}")
        if not os.path.isfile(abs_path):
            return _fail(f"Path is not a file: {req.path}")

        incomplete_source = _incomplete_source(ws_root, req.path)

        # Non-plain formats (PDF, EPUB, DOCX, RTF, HTML, ...) can't be read as
        # UTF-8 text; extract the embedded text layer so Raven can work with the
        # source material (TTSRequest text_file mode, creating narration .txt
        # files, etc.) directly.
        if not is_text_file(req.path):
            try:
                from services.execution.document_text import extract_document_text

                content_str = await extract_document_text(abs_path)
                source = "pdf-extract" if req.path.lower().endswith(".pdf") else "document-extract"
                if not req.line_numbers:
                    message = f"Read text from {req.path} ({len(content_str)} chars)"
                    return _ok(message, {"content": content_str, "path": req.path, "source": source,
                                         "total_lines": content_str.count("\n") + 1})
                # The agent's read: numbered 300-line pages with next_offset
                max_doc_lines = 300
                all_lines = content_str.splitlines()
                start = max(0, req.offset_lines - 1) if req.offset_lines > 0 else 0
                end = min(start + max_doc_lines, len(all_lines))
                page_lines = all_lines[start:end]
                total_doc_lines = len(all_lines)
                numbered = "\n".join(f"{(start + i + 1):>6}| {line}" for i, line in enumerate(page_lines))
                msg = f"Read text from {req.path} ({total_doc_lines} lines, offset={req.offset_lines})"
                if end < total_doc_lines:
                    msg += f" | file continues: read again with offset_lines={end + 1}"
                msg = _read_end_notes(
                    msg, end=end, total_lines=total_doc_lines, incomplete_source=incomplete_source
                )
                detail = {
                    "content": numbered,
                    "path": req.path,
                    "source": source,
                    "total_lines": total_doc_lines,
                    "next_offset": end + 1 if end < total_doc_lines else None,
                }
                if incomplete_source:
                    detail["incomplete_source"] = True
                return _ok(msg, detail)
            except Exception as e:
                log.error(f"Document read failed for {req.path}: {e}")
                return _fail(f"Failed to extract text from {req.path}: {e}")

        with open(abs_path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()

        # Stale-file guard: remember the exact version the model has seen.
        if req.summary_only:
            edit_checks.remember_view(abs_path, "".join(lines), 1, len(lines))

        # Strategy 3: Semantic Extraction (Signatures Only)
        if req.summary_only:
            ext = os.path.splitext(req.path)[1].lower()
            if ext in (".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs"):
                summary = []
                content_str = "".join(lines)

                if ext == ".py":
                    import ast
                    try:
                        tree = ast.parse(content_str)
                        for node in ast.walk(tree):
                            if isinstance(node, ast.ClassDef):
                                summary.append(f"Class: {node.name} (line {node.lineno})")
                            elif isinstance(node, ast.FunctionDef):
                                summary.append(f"Function: {node.name}({[a.arg for a in node.args.args]}) (line {node.lineno})")
                    except Exception as e:
                        log.warning(f"AST parse failed for {req.path}: {e}")

                if not summary:
                    lines_with_numbers = list(enumerate(lines, 1))

                    if ext in (".js", ".ts", ".jsx", ".tsx"):
                        func_pat = re.compile(r'(?:export\s+)?(?:async\s+)?function\s+([a-zA-Z0-9_$]+)\s*\(([^)]*)\)')
                        arrow_pat = re.compile(r'(?:export\s+)?const\s+([a-zA-Z0-9_$]+)\s*=\s*(?:async\s*)?\(([^)]*)\)\s*=>')
                        class_pat = re.compile(r'(?:export\s+)?class\s+([a-zA-Z0-9_$]+)')
                        interface_pat = re.compile(r'(?:export\s+)?(?:interface|type)\s+([a-zA-Z0-9_$]+)')

                        for line_num, line in lines_with_numbers:
                            line_strip = line.strip()
                            m = func_pat.match(line_strip)
                            if m:
                                summary.append(f"Function: {m.group(1)}({m.group(2).strip()}) (line {line_num})")
                                continue
                            m = arrow_pat.match(line_strip)
                            if m:
                                summary.append(f"ArrowFunction: {m.group(1)}({m.group(2).strip()}) (line {line_num})")
                                continue
                            m = class_pat.match(line_strip)
                            if m:
                                summary.append(f"Class: {m.group(1)} (line {line_num})")
                                continue
                            m = interface_pat.match(line_strip)
                            if m:
                                summary.append(f"Interface/Type: {m.group(1)} (line {line_num})")

                    elif ext == ".go":
                        func_pat = re.compile(r'^func\s+([a-zA-Z0-9_]+)\s*\(([^)]*)\)')
                        method_pat = re.compile(r'^func\s*\(\s*[^)]+\s*\)\s+([a-zA-Z0-9_]+)\s*\(([^)]*)\)')
                        type_pat = re.compile(r'^type\s+([a-zA-Z0-9_]+)\s+(struct|interface)')

                        for line_num, line in lines_with_numbers:
                            line_strip = line.strip()
                            m = func_pat.match(line_strip)
                            if m:
                                summary.append(f"Function: {m.group(1)}({m.group(2).strip()}) (line {line_num})")
                                continue
                            m = method_pat.match(line_strip)
                            if m:
                                summary.append(f"Method: {m.group(1)}({m.group(2).strip()}) (line {line_num})")
                                continue
                            m = type_pat.match(line_strip)
                            if m:
                                summary.append(f"Type ({m.group(2)}): {m.group(1)} (line {line_num})")

                    elif ext == ".rs":
                        fn_pat = re.compile(r'^(?:pub\s+)?(?:async\s+)?fn\s+([a-zA-Z0-9_]+)\s*(?:<[^>]*>)?\s*\(([^)]*)\)')
                        type_pat = re.compile(r'^(?:pub\s+)?(?:struct|enum|trait)\s+([a-zA-Z0-9_]+)')

                        for line_num, line in lines_with_numbers:
                            line_strip = line.strip()
                            m = fn_pat.match(line_strip)
                            if m:
                                summary.append(f"Function: {m.group(1)}({m.group(2).strip()}) (line {line_num})")
                                continue
                            m = type_pat.match(line_strip)
                            if m:
                                summary.append(f"Type/Trait: {m.group(1)} (line {line_num})")

                    elif ext == ".py":
                        func_pat = re.compile(r'^def\s+([a-zA-Z0-9_]+)\s*\(([^)]*)\)')
                        class_pat = re.compile(r'^class\s+([a-zA-Z0-9_]+)')
                        for line_num, line in lines_with_numbers:
                            line_strip = line.strip()
                            m = func_pat.match(line_strip)
                            if m:
                                summary.append(f"Function: {m.group(1)}({m.group(2).strip()}) (line {line_num})")
                                continue
                            m = class_pat.match(line_strip)
                            if m:
                                summary.append(f"Class: {m.group(1)} (line {line_num})")

                if summary:
                    content = "\n".join(summary)
                    return _ok(f"Semantic map for {req.path} ({len(summary)} symbols found)", {"content": content, "path": req.path})

        # Chunked Reading (Windowing) with numbered lines
        start = max(0, req.offset_lines - 1) if req.offset_lines > 0 else 0

        # Hardware Protection for 8GB VRAM constraints
        safe_limit = min(req.limit_lines if req.limit_lines and req.limit_lines > 0 else 300, 300)
        end = start + safe_limit

        chunk = lines[start:end]
        total_lines = len(lines)

        # Remember the window the model was given, so a later patch from this
        # view can be checked against the file's current content.
        first_seen = min(start + 1, max(total_lines, 1))
        last_seen = min(max(end, first_seen), max(total_lines, 1))
        edit_checks.remember_view(abs_path, "".join(lines), first_seen, last_seen)

        if not req.line_numbers:
            msg = f"Read {len(chunk)} lines from {req.path} (offset={req.offset_lines})"
            if end < total_lines:
                msg += f" | TRUNCATED for context safety: file has {total_lines} lines total."
            msg = _read_end_notes(
                msg, end=end, total_lines=total_lines, incomplete_source=incomplete_source
            )
            detail = {"content": "".join(chunk), "path": req.path, "total_lines": total_lines,
                      "start_line": start + 1}
            if incomplete_source:
                detail["incomplete_source"] = True
            return _ok(msg, detail)

        # Number every line: "  12| text"
        _nl = "\n"
        numbered = "\n".join(f"{(start + i + 1):>6}| {lines[start + i].rstrip(_nl)}" for i in range(len(chunk)))

        msg = f"Read {len(chunk)} lines from {req.path} (offset={req.offset_lines}, total={total_lines} lines)"
        next_offset = None
        if end < total_lines:
            next_offset = end + 1
            msg += f" | file continues: read again with offset_lines={next_offset}"
        msg = _read_end_notes(
            msg, end=end, total_lines=total_lines, incomplete_source=incomplete_source
        )

        detail = {
            "content": numbered,
            "path": req.path,
            "total_lines": total_lines,
            "start_line": start + 1,
            "next_offset": next_offset,
        }
        if incomplete_source:
            detail["incomplete_source"] = True
        return _ok(msg, detail)
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Workspace read failed: {e}")
        return _fail(str(e))

def _get_discovery_suggestion(path: str) -> str | None:
    """Dynamically discovers similar files in the workspace to help agents self-correct."""
    try:
        filename = os.path.basename(path)
        if not filename:
            return None

        root_dir = WORKSPACE_ROOT or "/workspace"
        matches = []
        for root, _, files in os.walk(root_dir):
            # Skip hidden directories like .git
            if "/.git" in root:
                continue
            for f in files:
                if f.lower() == filename.lower():
                    rel_path = os.path.relpath(os.path.join(root, f), root_dir)
                    matches.append(rel_path)

        if matches:
            # Filter out the exact path if it somehow matched
            matches = [m for m in matches if m != path]
            if matches:
                return f"Did you mean: {', '.join(matches[:3])}?"
    except Exception as e:
        log.warning(f"Discovery suggestion failed: {e}")
    return None

def _fail_with_discovery(path: str, message: str) -> ExecutionResult:
    suggestion = _get_discovery_suggestion(path)
    if suggestion:
        message += f" | {suggestion}"
    return _fail(message)

async def handle_workspace_write(req: WorkspaceFileWriteRequest) -> ExecutionResult:
    try:
        workspace_id = getattr(req, "workspace_id", None)
        user_ctx = getattr(req, "user_context", None)
        ws_root, ws_details = await _resolve_workspace_info(workspace_id, user_ctx)
        if ws_details:
            _require_capability(ws_details, "write")

        abs_path = resolve_safe_path(req.path, ws_root)
        exists = os.path.exists(abs_path)

        os.makedirs(os.path.dirname(abs_path), exist_ok=True)

        before: str | None = None
        if exists:
            with open(abs_path, encoding="utf-8", errors="replace") as f:
                before = f.read()

        append = bool(getattr(req, "append", False) and exists)
        content = (before or "") + req.content if append else req.content

        # Check every edit, not only at mission end: a full write must not be
        # kept when it introduces a syntax error the file did not already have.
        issues, warnings = await _introduced_syntax_errors(
            workspace_id, ws_root, req.path, before, content,
        )
        region = edit_checks.format_edited_region(before, content)
        if issues:
            return _syntax_block_error(req.path, issues, region)

        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(content)

        edit_checks.remember_view(abs_path, content)

        result_detail = {
            "path": req.path,
            "bytes": len(req.content),
            "created_new": not exists,
            "edited_region": region,
        }
        if append:
            result_detail["appended"] = True
        if warnings:
            result_detail["syntax_warnings"] = _warning_dicts(warnings)

        message = f"Successfully appended to {req.path}." if append else f"Successfully wrote to {req.path}."

        # Collision Detection: If creating a NEW file, check if it exists elsewhere
        if not exists:
            suggestion = _get_discovery_suggestion(req.path)
            if suggestion:
                message += f" | WARNING: {suggestion} You may have created a duplicate file in the wrong location."

        return _ok(message, result_detail)
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Workspace write failed: {e}")
        return _fail(str(e))

_FILE_NAME_MATCH_LIMIT = 50
# A match is reported as its whole line, and a single-line file (a narrated HTML
# deck with base64 slides) made one search a 51 MB response. Nobody reads past
# a few hundred characters of a hit.
_MATCH_TEXT_MAX_CHARS = 300
_FILE_NAME_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}


def _workspace_relative(path: str, search_root: str, ws_root: str) -> str:
    """A search hit's path relative to the workspace root.

    The search runs with ``search_root`` as its cwd and reports ``./name``;
    resolving that against the process cwd instead produced paths like
    ``../../../app/name``.
    """
    if not os.path.isabs(path):
        path = os.path.join(search_root, path)
    return os.path.relpath(os.path.normpath(path), ws_root)


def _matching_file_names(search_root: str, ws_root: str, query: str) -> list[str]:
    """Workspace paths whose name contains ``query`` (case-insensitive).

    Content search alone cannot find a video or an audio file: asked for "the
    mkv", it matched three lines of a script that mentioned one.
    """
    needle = (query or "").strip().lower()
    if not needle:
        return []
    try:
        pattern = re.compile(query, re.IGNORECASE)
    except re.error:
        pattern = None
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(search_root):
        dirnames[:] = sorted(d for d in dirnames if d not in _FILE_NAME_SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if needle in name.lower() or (pattern is not None and pattern.search(name)):
                found.append(os.path.relpath(os.path.join(dirpath, name), ws_root))
                if len(found) >= _FILE_NAME_MATCH_LIMIT:
                    return found
    return found


async def handle_workspace_search(req: WorkspaceSearchRequest) -> ExecutionResult:
    """Performs a ripgrep search in the workspace."""
    try:
        workspace_id = getattr(req, "workspace_id", None)
        user_ctx = getattr(req, "user_context", None)
        ws_root, ws_details = await _resolve_workspace_info(workspace_id, user_ctx)
        if ws_details:
            _require_capability(ws_details, "read")

        abs_search_path = resolve_safe_path(req.path, ws_root)

        # Build rg command. Search relative to the resolved path (cwd), not an
        # absolute arg, so it executes identically inside the sandbox container.
        cmd = ["rg", "--json", "-i", "--max-count", "100"]
        _search_rel = os.path.relpath(abs_search_path, ws_root).replace(os.sep, "/")
        if _search_rel == ".sources" or _search_rel.startswith(".sources/"):
            # .sources is intentionally git-ignored, but an explicit source
            # search must still find (and quote) the persisted evidence.
            cmd.append("--no-ignore")
        cmd.extend([req.query, "."])
        if req.include:
            cmd.extend(["-g", req.include])
        if req.exclude:
            cmd.extend(["-g", f"!{req.exclude}"])

        log.info(f"Running search in {abs_search_path}: {' '.join(cmd)}")
        try:
            rc, stdout, stderr = await _sandbox_run(workspace_id, ws_root, cmd, cwd=abs_search_path, timeout=30.0)
            if rc == -1 and "Executable or directory not found" in stderr:
                raise FileNotFoundError()
        except FileNotFoundError:
            log.info("ripgrep (rg) not found, falling back to grep")
            cmd = ["grep", "-rnI", "-e", req.query, "."]
            if req.include:
                cmd = ["grep", "-rnI", "--include", req.include, "-e", req.query, "."]
            rc, stdout, stderr = await _sandbox_run(workspace_id, ws_root, cmd, cwd=abs_search_path, timeout=30.0)
        except TimeoutError:
            return _fail("Search timed out after 30s")

        # Ripgrep returns 1 if no matches found, which isn't a failure in our case
        if rc not in (0, 1):
            return _fail(f"Search failed: {stderr}")

        matches = []
        import json
        total_cap = getattr(req, "max_results", 100)
        for line in stdout.splitlines():
            try:
                # Try parsing as JSON (rg output), otherwise treat as raw grep line
                data = json.loads(line)
                if data.get("type") == "match":
                    match_data = data.get("data", {})
                    matched_path = _workspace_relative(match_data.get("path", {}).get("text", ""), abs_search_path, ws_root)
                    # Apply glob filter if specified
                    if getattr(req, "glob", None):
                        import fnmatch
                        if not fnmatch.fnmatch(matched_path, req.glob):
                            continue
                    matches.append({
                        "path": matched_path,
                        "line": match_data.get("line_number"),
                        "text": match_data.get("lines", {}).get("text", "").strip()[:_MATCH_TEXT_MAX_CHARS]
                    })
                    if len(matches) >= total_cap:
                        break
            except Exception:
                # Basic grep fallback parsing
                parts = line.split(":", 2)
                if len(parts) >= 3:
                    matched_path = _workspace_relative(parts[0], abs_search_path, ws_root)
                    if getattr(req, "glob", None):
                        import fnmatch
                        if not fnmatch.fnmatch(matched_path, req.glob):
                            continue
                    matches.append({
                        "path": matched_path,
                        "line": parts[1],
                        "text": parts[2].strip()[:_MATCH_TEXT_MAX_CHARS]
                    })
                    if len(matches) >= total_cap:
                        break

        files = _matching_file_names(abs_search_path, ws_root, req.query)
        if not matches and not files:
            return _ok(f"No matches found for '{req.query}' in {req.path}", {"matches": [], "files": []})

        extra = ""
        if len(matches) >= total_cap:
            extra = f" ({total_cap}+ matches shown, more truncated)"

        return _ok(
            f"Found {len(files)} file names and {len(matches)} lines matching '{req.query}'{extra}",
            {"matches": matches, "files": files},
        )
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Workspace search failed: {e}")
        return _fail(str(e))


async def handle_workspace_list(req: WorkspaceListRequest) -> ExecutionResult:
    """List files under a path in the workspace, honouring .gitignore when ripgrep is there."""
    try:
        workspace_id = getattr(req, "workspace_id", None)
        user_ctx = getattr(req, "user_context", None)
        ws_root, ws_details = await _resolve_workspace_info(workspace_id, user_ctx)
        if ws_details:
            _require_capability(ws_details, "read")

        abs_path = resolve_safe_path(req.path, ws_root)
        if not os.path.isdir(abs_path):
            return _fail(f"Not a directory: {req.path}")

        cmd = ["rg", "--files", "--hidden"]
        if getattr(req, "glob", None):
            cmd.extend(["-g", req.glob])

        log.info(f"Listing files in {abs_path}: {' '.join(cmd)}")
        try:
            rc, stdout, stderr = await _sandbox_run(workspace_id, ws_root, cmd, cwd=abs_path, timeout=15.0)
            if rc == -1 and "Executable or directory not found" in stderr:
                raise FileNotFoundError()
        except FileNotFoundError:
            # Same fallback as search: no ripgrep, so find (without .gitignore, but skipping .git).
            log.info("ripgrep (rg) not found, falling back to find")
            cmd = ["find", ".", "-type", "f", "-not", "-path", "./.git/*"]
            if getattr(req, "glob", None):
                cmd.extend(["-name", req.glob])
            rc, stdout, stderr = await _sandbox_run(workspace_id, ws_root, cmd, cwd=abs_path, timeout=15.0)

        if rc not in (0, 1):
            return _fail(f"List failed: {stderr.strip()}")

        entries = []
        root_real = os.path.realpath(ws_root)
        for line in stdout.splitlines():
            p = line.strip()
            if p:
                rel = os.path.relpath(os.path.realpath(os.path.join(abs_path, p)), root_real)
                if rel == ".sources" or rel.startswith(".sources/"):
                    continue
                entries.append(rel)
                if len(entries) >= req.max_entries:
                    break

        extra = ""
        if len(entries) >= req.max_entries:
            extra = f" ({req.max_entries}+ entries shown, more truncated)"

        return _ok(f"Listed {len(entries)} entries in {req.path}{extra}", {"entries": entries, "path": req.path})
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Workspace list failed: {e}")
        return _fail(str(e))


async def handle_workspace_shell(req: WorkspaceShellRequest) -> ExecutionResult:
    """Executes an arbitrary shell command in the workspace."""
    try:
        workspace_id = getattr(req, "workspace_id", None)
        user_ctx = getattr(req, "user_context", None)
        ws_root, ws_details = await _resolve_workspace_info(workspace_id, user_ctx)

        # Resolve safe CWD
        safe_cwd = req.cwd if hasattr(req, 'cwd') and req.cwd else "."
        # Defensive: if the model copied local_path/resolved_path into cwd, strip it.
        safe_cwd = _strip_workspace_path_prefix(safe_cwd, ws_details) or "."
        abs_cwd = resolve_safe_path(safe_cwd, ws_root)

        # Determine the final command string
        final_cmd = ""
        if req.commands:
            final_cmd = " && ".join(req.commands)
        elif req.command:
            final_cmd = req.command
        else:
            return _fail("Neither 'command' nor 'commands' provided")

        # The command now executes inside the workspace's dedicated sandbox
        # container (see services.workspace_sandbox): only this workspace's
        # directory is mounted, it runs as a non-root user on a private network
        # with CPU/memory/PID limits, so runaway or destructive commands are
        # contained. The SYSTEM_BLOCKLIST below still hard-blocks commands that
        # could escape the sandbox (sudo, reboot, mkfs, iptables, ...).
        parsed = shlex.split(final_cmd)
        if not parsed:
            return _fail("Shell command is empty")

        base_command = parsed[0]
        normalized_command = f"{base_command}-{parsed[1]}" if base_command == "git" and len(parsed) > 1 else base_command

        # Guardrail: hard-block truly dangerous system-level commands regardless
        # of context (e.g. sudo, reboot, mkfs). These can compromise the host and
        # must never be executed from a workspace shell.
        _blocked_token = next((t for t in parsed if t in SYSTEM_BLOCKLIST_COMMANDS), None)
        if _blocked_token is not None:
            return _fail(
                f"Command blocked: '{_blocked_token}' is not permitted in a workspace shell.",
                {"error": "command_blocked", "command": final_cmd, "blocked_token": _blocked_token},
            )

        # Strip a redundant leading "cd <dir> &&"; the command already executes with
        # its cwd at the workspace root, and agents often prepend "cd /workspace".
        _cd = re.match(r"^\s*cd\s+(\S+)(?:\s*(?:&&|;)\s*)?", final_cmd)
        if _cd and _cd.group(1) in ("/workspace", ws_root, os.path.dirname(ws_root)):
            final_cmd = final_cmd[_cd.end():].lstrip()
            parsed = shlex.split(final_cmd)
            if parsed:
                base_command = parsed[0]

        # Enforce capability constraints on the workspace
        if ws_details:
            # Determine required capability based on command type
            if base_command in {"python", "python3"} and parsed[1:3] == ["-m", "pytest"]:
                required_cap = "pytest"
            elif base_command == "git":
                required_cap = "git_write" if len(parsed) > 1 and parsed[1] not in {"status", "diff", "log", "show"} else "git_status"
            elif normalized_command in CODE_EDITING_SHELL_COMMANDS and normalized_command not in READ_ONLY_SHELL_COMMANDS:
                # Only require write for commands that are exclusively in CODE_EDITING list
                required_cap = "write"
            else:
                # All other allowed commands (including read-only and overlapping commands like cat)
                required_cap = "read"
            _require_capability(ws_details, required_cap)

        # Resolve GitHub auth for this command. Secrets are sourced ONLY from the
        # Identity service via user_context (already decrypted), never from
        # .env/os.environ, so a missing integration yields no fallback token.
        def _resolve_gh_tok() -> str | None:
            tok = None
            if isinstance(user_ctx, dict):
                tok = user_ctx.get("github_token")
            elif user_ctx is not None:
                tok = getattr(user_ctx, "github_token", None)
            return tok if isinstance(tok, str) and tok else None

        # Proactive auth check: git push requires an authenticated remote.
        if base_command == "git" and len(parsed) > 1 and parsed[1] == "push":
            gh_tok_check = _resolve_gh_tok()
            if not gh_tok_check:
                return _fail(
                    "Git push requires authentication, but no GitHub/Git token is present. "
                    "Connect a GitHub account (Settings) or provide GITHUB_TOKEN so Raven can push.",
                    {"error": "auth_required", "command": final_cmd},
                )

        # Guardrail: a workspace may ONLY push to its OWN designated repository
        # (its repo_url, or a repo Raven created via `gh repo create`). There is
        # no hardcoded allow/deny list; any push to a different repo (e.g.
        # SharedLLM from a throwaway test workspace) is refused. We gate `git
        # push` only; configuring a remote is allowed, and the push itself is
        # what must be protected (this also avoids order-dependence on
        # create-then-push vs push-then-create).
        if base_command == "git" and len(parsed) > 1 and parsed[1] == "push":
            from .git import push_allowed
            _target_url = None
            _url_m = re.search(r"git\s+push\b.*?\b(https?://\S+|\S+@\S+:\S+|\S+\.git)\b", final_cmd)
            if _url_m:
                _target_url = _url_m.group(1)
            if _target_url is None:
                try:
                    _rc, _out, _err = await _sandbox_run(
                        workspace_id, ws_root, ["git", "remote", "get-url", "origin"], cwd=abs_cwd, timeout=10.0
                    )
                    if _rc == 0 and _out.strip():
                        _target_url = _out.strip()
                except Exception:
                    _target_url = None
            if _target_url is not None:
                _ws_repo_url = (ws_details or {}).get("repo_url")
                _allowed, _reason = push_allowed(_ws_repo_url, _target_url)
                if not _allowed:
                    return _fail(
                        _reason,
                        {"error": "repo_push_scope_blocked", "command": final_cmd},
                    )

        log.info(f"Executing shell command: {final_cmd} in {abs_cwd}")
        # Enforce a max timeout. Builds (cargo build, npm install, go build),
        # CI-equivalent runs, and dependency fetches routinely exceed 300s, so the
        # ceiling is raised to 1800s. The schema also permits requesting up to
        # 1800s; anything higher is clamped here for safety.
        safe_timeout = min(req.timeout or 600, 1800)

        # Build the sandbox environment. Start from the user's Identity
        # integration secrets (github_token, git_token, gitlab_token,
        # nextcloud_*, ha_token, api_key) mapped to standard env names, then
        # overlay the workspace's own env/secret overrides. Secrets come ONLY
        # from the Identity service (user_context), never .env/os.environ.
        # This is injected for EVERY command (not just gh/git/python) so all
        # tools (terraform, aws, gcloud, node, rust, ...) see the user's creds.
        ws_env = (ws_details or {}).get("env") or {}
        # Only the user's own integration credentials plus the workspace's own
        # overrides. Passing os.environ.copy() here handed the sandbox the
        # execution service's whole environment (INTERNAL_SECRET, FERNET_KEY,
        # cloud keys) -- exactly what workspace_sandbox's allowlist exists to
        # prevent -- and a hardcoded HOME=/home/sharedllm that only exists in the
        # gateway image, so npm/pip/git inside the sandbox failed with EACCES.
        # HOME is chosen by the sandbox itself, from the container's passwd entry.
        cmd_env = build_sandbox_env(user_ctx, ws_env)
        cmd_env.pop("HOME", None)
        cmd_env["GH_PROMPT_DISABLED"] = "1"
        _gh_tok = cmd_env.get("GITHUB_TOKEN")
        if _gh_tok and base_command == "git":
            # Native git over HTTPS authenticates via the injected token.
            cmd_env["GIT_TERMINAL_PROMPT"] = "0"
            cmd_env["GIT_CONFIG_COUNT"] = "1"
            cmd_env["GIT_CONFIG_KEY_0"] = "credential.helper"
            cmd_env["GIT_CONFIG_VALUE_0"] = (
                f"!f() {{ echo username=x-access-token; echo password={_gh_tok}; }}; f"
            )

        try:
            rc, stdout, stderr = await _sandbox_run(
                workspace_id, ws_root, final_cmd, cwd=abs_cwd, timeout=safe_timeout, shell=True, env=cmd_env
            )
        except TimeoutError:
            tb_str = traceback.format_exc()
            log.error(f"[WORKSPACE SHELL TIMEOUT] Command: {final_cmd}\n{tb_str}")
            detail = {
                "command": final_cmd,
                "cwd": abs_cwd,
                "timeout": safe_timeout,
                "error_type": "TimeoutError",
                "traceback": tb_str,
                "stdout": "",
                "stderr": f"Command timed out after {safe_timeout}s",
            }
            return _fail(f"Command timed out after {safe_timeout}s", detail)

        # Cap stdout and stderr separately; save full output to file so nothing is lost.
        _SHELL_OUTPUT_CAP = 10000
        _raven_dir = os.path.join(ws_root, ".raven")
        with contextlib.suppress(OSError):
            os.makedirs(_raven_dir, exist_ok=True)
        output_file = os.path.join(_raven_dir, "last_output.txt")

        full_stdout = str(stdout)
        full_stderr = str(stderr)
        full_text = full_stdout
        if full_stderr:
            full_text = full_stdout + "\n--- stderr ---\n" + full_stderr

        # Save full output to file
        try:
            with open(output_file, "w", encoding="utf-8") as f:
                f.write(full_text)
        except Exception:
            pass

        # Cap stdout: keep head, cap, then tail
        def _cap_tail(s: str, cap: int) -> str:
            if len(s) <= cap:
                return s
            return "...[TRUNCATED, " + str(len(s) - cap) + " chars omitted]...\n" + s[-cap:]

        safe_stdout = _cap_tail(full_stdout, _SHELL_OUTPUT_CAP)
        safe_stderr = _cap_tail(full_stderr, _SHELL_OUTPUT_CAP)

        # Build detail: stderr tail survives truncation
        detail = {
            "command": final_cmd,
            "cwd": abs_cwd,
            "stdout": safe_stdout,
            "stderr": safe_stderr,
            "returncode": rc,
            "full_output": ".raven/last_output.txt, read it with offset_lines",
        }

        if rc == 0:
            # After a successful push from a workspace that had no designated
            # repo, bind the pushed URL so the per-workspace push-scope guardrail
            # becomes effective for future pushes (create-then-push flow).
            if base_command == "git" and len(parsed) > 1 and parsed[1] == "push" and _target_url:
                try:
                    await _bind_workspace_repo(workspace_id, _target_url)
                except Exception:
                    log.debug("best-effort repo_url bind after push failed", exc_info=True)
            cmd_prefix = (req.command or " && ".join(req.commands or []) or "<empty>")[:50]
            msg = f"Command executed successfully: {cmd_prefix}..."
            if safe_stdout != full_stdout or safe_stderr != full_stderr:
                msg += f" (full output: {detail['full_output']})"
            return _ok(msg, detail)
        else:
            if rc == 1 and not full_stderr and _last_stage_is_search(final_cmd):
                # grep/rg and friends exit 1 for "nothing found", not for a
                # broken command: an empty result is a valid answer to a search.
                # Exit 2 or any diagnostic still means a real failure.
                cmd_prefix = (req.command or " && ".join(req.commands or []) or "<empty>")[:50]
                detail["matches"] = 0
                return _ok(f"No matches: {cmd_prefix}", detail)
            log.error(f"[WORKSPACE SHELL FAIL] command='{final_cmd}' rc={rc} cwd={abs_cwd}\nstdout: {safe_stdout}\nstderr: {safe_stderr}")
            message, hint = _shell_failure_message(rc, full_stdout, full_stderr)
            if hint:
                detail["install_hint"] = hint
            if safe_stdout != full_stdout or safe_stderr != full_stderr:
                message = f"{message} (full output: {detail['full_output']})"
            return _fail(message, detail)

    except HTTPException:
        raise
    except Exception as e:
        tb_str = traceback.format_exc()
        log.error(f"[WORKSPACE SHELL ERROR] command='{final_cmd if 'final_cmd' in dir() else '<unknown>'}'\n{tb_str}")
        detail = {
            "command": final_cmd if 'final_cmd' in dir() else "<unknown>",
            "cwd": abs_cwd if 'abs_cwd' in dir() else "<unknown>",
            "error_type": type(e).__name__,
            "error_message": str(e),
            "traceback": tb_str,
        }
        return _fail(f"Workspace shell execution failed: {e}", detail)

def _compute_unified_diff(old_text: str, new_text: str, max_lines: int = 60) -> str:
    """Return a short unified diff between old_text and new_text, capped at max_lines."""
    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    diff = list(difflib.unified_diff(old_lines, new_lines, fromfile="old", tofile="new"))
    # Cap at max_lines, keeping the header and trailing context
    if len(diff) > max_lines:
        # Keep header, first half, and tail
        header = diff[:3]  # ---/+++/@@ lines
        tail_start = max(3, len(diff) - (max_lines - 3))
        diff = [*header, "@@ ... (diff truncated, " + str(len(diff) - max_lines) + " lines omitted) ... @@\n", *diff[tail_start:]]
    return "".join(diff)


def _exact_find_occurrences(content: str, old_text: str) -> list[int]:
    """Return list of start positions where old_text occurs exactly in content."""
    if not old_text:
        return []
    positions = []
    start = 0
    while True:
        pos = content.find(old_text, start)
        if pos == -1:
            break
        positions.append(pos)
        start = pos + 1
    return positions


class EditValidationError(Exception):
    """A chunk that cannot be applied exactly; carries the diagnostic detail."""

    def __init__(self, message: str, detail: dict | None = None):
        super().__init__(message)
        self.message = message
        self.detail = detail or {}


def _insert_after_line(content: str, line_no: int, new_text: str, idx: int) -> str:
    """Insert new_text after the 1-based line_no, keeping newline boundaries sane."""
    lines = content.splitlines(keepends=True)
    if not lines:
        if line_no != 1:
            raise EditValidationError(
                f"Chunk {idx}: insert_line {line_no} is beyond the end of the empty file.",
                {"insert_line": line_no, "total_lines": 0},
            )
        return new_text if new_text.endswith("\n") else new_text + "\n"
    if line_no > len(lines):
        raise EditValidationError(
            f"Chunk {idx}: insert_line {line_no} is beyond the end of the file "
            f"({len(lines)} lines).",
            {
                "insert_line": line_no,
                "total_lines": len(lines),
                "last_lines": edit_checks.format_region(content, [(max(1, len(lines) - 5), len(lines))]),
            },
        )
    insertion = new_text if new_text.endswith("\n") else new_text + "\n"
    if line_no == len(lines) and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    lines.insert(line_no, insertion)
    return "".join(lines)


def _apply_chunks(content: str, chunks, path: str) -> tuple[str, list[str]]:
    """Apply every chunk to an in-memory copy, or raise with a concrete reason.

    Chunks run sequentially, so a later chunk can target text an earlier chunk
    produced. Nothing is written until every chunk has matched exactly.
    """
    working = content
    diffs: list[str] = []
    for idx, chunk in enumerate(chunks, start=1):
        old = chunk.old_text or ""
        new = chunk.new_text or ""

        if chunk.insert_line is not None:
            working = _insert_after_line(working, chunk.insert_line, new, idx)
            diffs.append(_compute_unified_diff(old, new))
            continue

        if not old:
            # Legacy append behaviour: an empty old_text with no position means
            # "add this at the end of the file".
            if not working.endswith("\n"):
                working += "\n"
            working += new
            if not working.endswith("\n"):
                working += "\n"
            diffs.append(_compute_unified_diff(old, new))
            continue

        positions = _exact_find_occurrences(working, old)

        if chunk.replace_all:
            if not positions:
                report = edit_checks.closest_match_report(working, old)
                raise EditValidationError(
                    f"Chunk {idx}: not found in {path} (replace_all=true but 0 matches). "
                    f"Closest lines are shown in detail.closest_match.",
                    {"chunk": idx, "closest_match": report},
                )
            working = working.replace(old, new)
            diffs.append(_compute_unified_diff(old, new))
            continue

        if len(positions) == 0:
            report = edit_checks.closest_match_report(working, old)
            raise EditValidationError(
                f"Chunk {idx}: old_text not found in {path}. Nothing was changed; "
                f"the closest matching lines are in detail.closest_match; fix the "
                f"whitespace/characters or use insert_line.",
                {"chunk": idx, "closest_match": report},
            )
        if len(positions) > 1:
            report = edit_checks.closest_match_report(working, old, positions)
            line_numbers = [working.count("\n", 0, p) + 1 for p in positions]
            raise EditValidationError(
                f"Chunk {idx}: old_text matches {len(positions)} times in {path} "
                f"(lines {', '.join(map(str, line_numbers))}). Add more surrounding "
                f"lines so it matches exactly once, or set replace_all=true.",
                {"chunk": idx, "matches": line_numbers, "closest_match": report},
            )

        pos = positions[0]
        working = working[:pos] + new + working[pos + len(old):]
        diffs.append(_compute_unified_diff(old, new))

    return working, diffs


def _stale_view_error(path: str, view: dict) -> ExecutionResult:
    start = int(view.get("start_line") or 1)
    end = int(view.get("end_line") or view.get("total_lines") or start)
    return _error(
        f"{path} changed since you last read it; re-read lines {start}-{end} first. "
        f"Nothing was changed.",
        {"path": path, "stale": True, "re_read_from": start, "re_read_to": end},
    )


async def _syntax_issues(
    workspace_id: str | None, ws_root: str, rel_path: str, content: str,
) -> tuple[list, list]:
    """``(fatal_issues, warnings)`` for one candidate file content.

    Runs only the cheap checker for the file's language, bounded by
    ``EDIT_CHECK_TIMEOUT``. A missing tool or a timeout means "not checked",
    never a failure: pre-existing errors must not block an unrelated edit.
    """
    language = edit_checks.language_of(rel_path)
    if not language:
        return [], []

    if language == "json":
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            return [edit_checks.SyntaxIssue(
                exc.lineno, exc.colno, "JSONDecodeError", exc.msg,
            )], []
        return [], []

    commands = edit_checks.syntax_commands(rel_path)
    if not commands:
        return [], []

    raven_dir = os.path.join(ws_root, ".raven")
    os.makedirs(raven_dir, exist_ok=True)
    workdir = tempfile.mkdtemp(prefix="edit-check-", dir=raven_dir)
    suffix = os.path.splitext(rel_path)[1] or ".txt"
    candidate = os.path.join(workdir, f"candidate{suffix}")
    try:
        with open(candidate, "w", encoding="utf-8") as handle:
            handle.write(content)
        # The sandbox runs as its own uid; it must be able to read the file and
        # write __pycache__ beside it. The directory is temporary and removed.
        os.chmod(workdir, 0o777)
        os.chmod(candidate, 0o644)

        issues: list = []
        warnings: list = []
        loop = asyncio.get_running_loop()
        deadline = loop.time() + edit_checks.EDIT_CHECK_TIMEOUT
        for label, argv in commands:
            # One shared budget per content check (~5 s), so a second checker
            # can never double the wait on an edit.
            remaining = deadline - loop.time()
            if remaining <= 0.5:
                break
            try:
                rc, out, err = await _sandbox_run(
                    workspace_id, ws_root, [*argv, candidate], cwd=ws_root,
                    timeout=min(edit_checks.EDIT_CHECK_TIMEOUT, remaining),
                )
            except Exception:
                log.debug("edit syntax check %s failed", label, exc_info=True)
                continue
            # -1 missing executable, 124/125 sandbox timeout/unavailable,
            # 126/127 shell "cannot execute"/"not found": all mean "skipped".
            if rc in (-1, 124, 125, 126, 127):
                continue
            parsed = edit_checks.parse_syntax_output(label, "\n".join(x for x in (out, err) if x))
            if label == "ruff":
                fatal, style = edit_checks.split_ruff_issues(parsed)
                issues.extend(fatal)
                warnings.extend(style)
            elif label == "tsc":
                # Only TS1xxx are syntax errors; TS2xxx are type/module noise
                # that a one-file check cannot judge fairly.
                fatal = [i for i in parsed if i.code.startswith("TS1")]
                warnings.extend(i for i in parsed if not i.code.startswith("TS1"))
                issues.extend(fatal)
            else:
                issues.extend(parsed)
        return edit_checks._dedupe(issues), warnings
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


async def _introduced_syntax_errors(
    workspace_id: str | None, ws_root: str, rel_path: str, before: str | None, after: str,
) -> tuple[list, list]:
    """Fatal errors the edit adds, plus non-fatal warnings from the new content.

    The pre-edit content is checked only when the new content has a problem, so
    a clean edit costs one pass. Line numbers are ignored when comparing, so an
    existing error shifted by the edit still counts as pre-existing.
    """
    new_issues, warnings = await _syntax_issues(workspace_id, ws_root, rel_path, after)
    if not new_issues:
        return [], warnings
    old_issues = []
    if before is not None:
        old_issues, _ = await _syntax_issues(workspace_id, ws_root, rel_path, before)
    return edit_checks.new_issues_only(new_issues, old_issues), warnings


def _syntax_block_error(path: str, issues: list, region: str) -> ExecutionResult:
    described = "; ".join(
        f"line {issue.line}: {issue.message}" if issue.line else issue.message
        for issue in issues[:5]
    )
    return _error(
        f"Refused the edit to {path}: it introduces "
        f"{len(issues)} new syntax error(s) ({described}). The file was left unchanged.",
        {
            "path": path,
            "reverted": True,
            "syntax_errors": [issue.to_dict() for issue in issues],
            "edited_region": region,
        },
    )


def _warning_dicts(warnings: list) -> list[dict]:
    return [issue.to_dict() for issue in warnings[:20]]


async def handle_workspace_patch(req: WorkspaceFilePatchRequest) -> ExecutionResult:
    try:
        workspace_id = getattr(req, "workspace_id", None)
        user_ctx = getattr(req, "user_context", None)
        ws_root, ws_details = await _resolve_workspace_info(workspace_id, user_ctx)
        if ws_details:
            _require_capability(ws_details, "write")

        abs_path = resolve_safe_path(req.path, ws_root)
        if not os.path.exists(abs_path):
            return _fail_with_discovery(req.path, f"File not found for patching: {req.path}")

        with open(abs_path, encoding="utf-8", errors="replace") as f:
            original_content = f.read()

        # Stale-file guard: a patch written from a view the model read before a
        # shell command (or another writer) changed the file is refused. A full
        # Write is not guarded: it is meant to replace the whole file.
        stale = edit_checks.changed_since_view(abs_path, original_content)
        if stale:
            return _stale_view_error(req.path, stale)

        try:
            content, _diffs = _apply_chunks(original_content, req.chunks, req.path)
        except EditValidationError as exc:
            detail = {"path": req.path, "errors": [exc.message], **exc.detail}
            return _error(f"Patch validation failed for {req.path}: {exc.message}", detail)

        issues, warnings = await _introduced_syntax_errors(
            workspace_id, ws_root, req.path, original_content, content,
        )
        region = edit_checks.format_edited_region(original_content, content)

        if issues:
            return _syntax_block_error(req.path, issues, region)

        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(content)

        edit_checks.remember_view(abs_path, content)

        result_detail = {
            "path": req.path,
            "chunks_applied": len(req.chunks),
            "diff": _compute_unified_diff(original_content, content),
            "edited_region": region,
        }
        if warnings:
            result_detail["syntax_warnings"] = _warning_dicts(warnings)
        if req.commit_after:
            result_detail["commit_pending"] = True

        return _ok(
            f"Applied {len(req.chunks)} patch(es) to {req.path}.",
            result_detail,
        )
    except HTTPException:
        raise
    except Exception as e:
        tb_str = traceback.format_exc()
        log.error(f"[WORKSPACE PATCH ERROR] path='{getattr(req, 'path', '<unknown>')}'\n{tb_str}")
        detail = {
            "path": getattr(req, "path", "<unknown>"),
            "error_type": type(e).__name__,
            "error_message": str(e),
            "traceback": tb_str,
        }
        return _fail(f"Workspace patch failed: {e}", detail)

async def handle_workspace_multi_edit(req: MultiFileEditRequest) -> ExecutionResult:
    """Patch several files atomically: every chunk and file passes, or none is written."""
    try:
        workspace_id = getattr(req, "workspace_id", None)
        user_ctx = getattr(req, "user_context", None)
        ws_root, ws_details = await _resolve_workspace_info(workspace_id, user_ctx)
        if ws_details:
            _require_capability(ws_details, "write")

        if not req.edits:
            return _error("MultiFileEditRequest.edits is empty; nothing was changed.", {"path": None})

        # Merge duplicate paths in order so a model that lists one file twice
        # still gets both sets of chunks instead of the last write winning.
        merged: dict[str, list] = {}
        order: list[str] = []
        for edit in req.edits:
            if edit.file_path not in merged:
                merged[edit.file_path] = []
                order.append(edit.file_path)
            merged[edit.file_path].extend(edit.chunks)

        prepared: list[dict] = []
        for rel_path in order:
            abs_path = resolve_safe_path(rel_path, ws_root)
            if not os.path.exists(abs_path):
                return _fail_with_discovery(rel_path, f"File not found for patching: {rel_path}")
            with open(abs_path, encoding="utf-8", errors="replace") as f:
                original = f.read()

            stale = edit_checks.changed_since_view(abs_path, original)
            if stale:
                return _stale_view_error(rel_path, stale)

            try:
                updated, _ = _apply_chunks(original, merged[rel_path], rel_path)
            except EditValidationError as exc:
                return _error(
                    f"Patch validation failed for {rel_path}: {exc.message} Nothing was written.",
                    {"path": rel_path, "errors": [exc.message], **exc.detail},
                )

            issues, warnings = await _introduced_syntax_errors(
                workspace_id, ws_root, rel_path, original, updated,
            )
            region = edit_checks.format_edited_region(original, updated)
            if issues:
                blocked = _syntax_block_error(rel_path, issues, region)
                blocked.message = (
                    f"Refused the multi-file edit: {rel_path} would introduce "
                    f"{len(issues)} new syntax error(s). No file was changed. {blocked.message}"
                )
                blocked.detail["path"] = rel_path
                return blocked

            prepared.append({
                "path": rel_path,
                "abs_path": abs_path,
                "before": original,
                "after": updated,
                "region": region,
                "warnings": warnings,
            })

        # All files validate: write them. On an OS-level failure partway through,
        # put back everything already written so the call stays all-or-none.
        written: list[dict] = []
        try:
            for item in prepared:
                # Record before writing: a failure mid-write must restore this
                # file too, not only the ones that completed.
                written.append(item)
                with open(item["abs_path"], "w", encoding="utf-8") as f:
                    f.write(item["after"])
        except Exception:
            for item in written:
                try:
                    with open(item["abs_path"], "w", encoding="utf-8") as f:
                        f.write(item["before"])
                except Exception:
                    log.error("failed to restore %s after a multi-edit failure", item["path"], exc_info=True)
            raise

        for item in prepared:
            edit_checks.remember_view(item["abs_path"], item["after"])

        files = []
        all_warnings = []
        for item in prepared:
            entry = {
                "path": item["path"],
                "chunks_applied": len(merged[item["path"]]),
                "diff": _compute_unified_diff(item["before"], item["after"]),
                "edited_region": item["region"],
            }
            if item["warnings"]:
                entry["syntax_warnings"] = _warning_dicts(item["warnings"])
                all_warnings.extend(entry["syntax_warnings"])
            files.append(entry)

        detail = {"files": files, "files_edited": len(files)}
        if all_warnings:
            detail["syntax_warnings"] = all_warnings
        return _ok(f"Applied edits to {len(files)} file(s) atomically.", detail)
    except HTTPException:
        raise
    except Exception as e:
        tb_str = traceback.format_exc()
        log.error(f"[WORKSPACE MULTI EDIT ERROR]\n{tb_str}")
        return _fail(f"Workspace multi-file edit failed: {e}", {
            "error_type": type(e).__name__,
            "error_message": str(e),
            "traceback": tb_str,
        })


async def handle_workspace_lint(req) -> ExecutionResult:
    """Auto-detect and run the appropriate linter for the given file."""
    try:
        workspace_id = getattr(req, "workspace_id", None)
        user_ctx = getattr(req, "user_context", None)
        ws_root = None
        ws_details = None
        if workspace_id:
            try:
                ws_root, ws_details = await _resolve_workspace_info(workspace_id, user_ctx)
            except HTTPException:
                ws_root = None
        if not ws_root:
            ws_root = WORKSPACE_ROOT
        else:
            if ws_details:
                _require_capability(ws_details, "read")

        abs_path = resolve_safe_path(req.path, ws_root)
        if not os.path.exists(abs_path):
            return _fail(f"File not found: {req.path}")
        _rel_lint = os.path.relpath(abs_path, ws_root).replace(os.sep, "/")
        if _rel_lint == ".sources" or _rel_lint.startswith(".sources/"):
            return _ok(
                "Skipped lint: .sources/ holds fetched citation evidence, not deliverables.",
                {"path": req.path, "skipped": True, "lint_skipped": "internal_sources"},
            )

        ext = os.path.splitext(req.path)[1].lower()
        forced = (req.linter or "").strip().lower()
        results = []
        passed = True
        verified = False  # becomes True once any real checker actually runs

        async def _run(cmd):
            try:
                rc, stdout, stderr = await _sandbox_run(workspace_id, ws_root, cmd, cwd=ws_root, timeout=30.0)
                if rc == -1 and "Executable or directory not found" in stderr:
                    raise FileNotFoundError()
                return rc, stdout.strip(), stderr.strip()
            except TimeoutError:
                return -2, "", "Timeout expired after 30s"
            except FileNotFoundError:
                return -1, "", f"Tool not found: {cmd[0]}"

        async def _lint_step(tool, args, label=None):
            """Run one linter/compiler. Returns True if the tool actually ran.

            A MISSING tool is recorded as skipped (not a code failure) so the
            caller can see verification never actually happened. Previously a
            missing binary was silently dropped, which let the gate report
            "clean" for code that was never checked at all; wrong information
            that let error-ridden code pass."""
            rc, out, err = await _run([tool, *args, str(abs_path)])
            if rc == -1 and "Tool not found" in err:
                results.append({"tool": label or tool, "returncode": None, "skipped": True, "output": f"{tool} not installed in sandbox"})
                return False
            nonlocal verified
            verified = True
            results.append({"tool": label or tool, "returncode": rc, "output": out or err})
            if rc != 0:
                nonlocal passed
                passed = False
            return True

        # Python
        if ext == ".py" or forced in ("ruff", "black", "flake8", "python"):
            # Syntax check first: catches malformed files (missing imports, broken syntax)
            rc, out, err = await _run(["python3", "-m", "py_compile", str(abs_path)])
            if rc == -1:
                return _ok("Python compiler not available; skipping lint.", {"path": req.path, "skipped": True})
            verified = True
            results.append({"tool": "py_compile", "returncode": rc, "output": out or err})
            if rc != 0:
                passed = False
            else:
                # Ruff: fast modern linter + formatter (replaces flake8, black, isort).
                # The write gate fails on real errors only (E9/F63/F7/F82 syntax and
                # undefined names); cosmetic style findings (EXE001 shebang without the
                # executable bit, E501, ...) are diagnostics and must not block a write.
                rc, out, err = await _run(["ruff", "check", "--output-format=concise", "--no-cache", str(abs_path)])
                if rc == -1 and "Tool not found" in err:
                    results.append({"tool": "ruff", "returncode": None, "skipped": True, "output": "ruff not installed in sandbox"})
                else:
                    verified = True
                    results.append({"tool": "ruff", "returncode": rc, "output": out or err})
                    if rc != 0:
                        fatal, _style = edit_checks.split_ruff_issues(
                            edit_checks.parse_syntax_output("ruff", "\n".join([x for x in (out, err) if x]))
                        )
                        if fatal:
                            passed = False
                # Pyflakes as a second opinion for undefined names (F821/F405)
                await _lint_step("python3", ["-m", "pyflakes"])

        # JavaScript / TypeScript
        elif ext in (".js", ".ts", ".jsx", ".tsx", ".mjs") or forced == "eslint":
            fix_flag = ["--fix"] if req.fix else []
            had_eslint = await _lint_step("eslint", fix_flag)
            # eslint may be absent in older sandboxes; at minimum syntax-check
            # JS with node so parse errors are still caught (no silent skip).
            if not had_eslint and ext in (".js", ".jsx", ".mjs"):
                await _lint_step("node", ["--check", str(abs_path)], label="node --check")
            if ext in (".ts", ".tsx") and not req.fix:
                # tsc type-check (no emit) catches undefined names in TS too
                await _lint_step("tsc", ["--noEmit", "--skipLibCheck"])

        # Shell
        elif ext in (".sh", ".bash") or forced == "shellcheck":
            await _lint_step("shellcheck", ["-S", "error"])

        # Go
        elif ext == ".go" or forced == "go":
            # gofmt -l prints the file path when it is NOT gofmt-clean (exits 0
            # either way) => treat non-empty output as a finding, not a tool miss.
            rc, out, err = await _run(["gofmt", "-l", str(abs_path)])
            if rc == -1 and "Tool not found" in err:
                results.append({"tool": "gofmt", "returncode": None, "skipped": True, "output": "gofmt not installed in sandbox"})
            else:
                verified = True
                results.append({"tool": "gofmt", "returncode": rc, "output": out or err or "(formatted)"})
                if out.strip():
                    passed = False
            # go vet: undefined symbols / wrong arg counts (needs module context)
            await _lint_step("go", ["vet", "./..."], label="go vet")
            # go build: REAL compile check (syntax + type errors). For a single
            # file this only works when the package is self-contained, but it
            # catches the common errors and never silently lies about passing.
            await _lint_step("go", ["build", "-o", "/dev/null", str(abs_path)], label="go build")

        # Rust
        elif ext == ".rs" or forced == "rust":
            # rustfmt --check: formatting + parse errors (exits non-zero if unformatted)
            await _lint_step("rustfmt", ["--check", "--edition", "2021"])
            # Real compile/type check. `rustc` on a lone .rs file false-fails for
            # normal bin/lib files (no main / split modules), so only run cargo
            # when a project is actually present; otherwise report the gap.
            cargo_toml = os.path.join(os.path.dirname(abs_path), "Cargo.toml")
            if os.path.exists(cargo_toml):
                await _lint_step("cargo", ["check", "--offline"], label="cargo check")
            else:
                results.append({"tool": "cargo check", "returncode": None, "skipped": True,
                                "output": "no Cargo.toml here; compile check requires a Cargo project"})

        # C / C++
        elif ext in (".c", ".h", ".cpp", ".cc", ".cxx", ".hpp") or forced in ("gcc", "clang"):
            cc = "g++" if ext in (".cpp", ".cc", ".cxx", ".hpp") else "gcc"
            await _lint_step(cc, ["-fsyntax-only"])
            await _lint_step("clang", ["-fsyntax-only"])

        # Java
        elif ext == ".java" or forced == "java":
            await _lint_step("javac", ["-d", "/dev/null"])

        # Ruby
        elif ext == ".rb" or forced == "ruby":
            await _lint_step("ruby", ["-c"])

        # Lua
        elif ext == ".lua" or forced == "lua":
            await _lint_step("luac", ["-p"])

        # PHP
        elif ext == ".php" or forced == "php":
            await _lint_step("php", ["-l"])

        # JSON
        elif ext == ".json" or forced == "json":
            await _lint_step("python3", ["-m", "json.tool"])

        # YAML / ESPHome
        elif ext in (".yaml", ".yml") or forced in ("yamllint", "esphome"):
            is_esphome_file = forced == "esphome"
            if not is_esphome_file:
                try:
                    with open(abs_path, encoding="utf-8", errors="ignore") as f:
                        head = f.read(2048)
                        if "esphome:" in head or "esp32:" in head or "esp8266:" in head or "substitutions:" in head:
                            is_esphome_file = True
                except Exception:
                    pass
            ran = False
            if is_esphome_file:
                ran = await _lint_step("esphome", ["config"], label="esphome config")
                if not ran:
                    ran = await _lint_step("yamllint", ["-d", "relaxed"])
            else:
                ran = await _lint_step("yamllint", ["-d", "relaxed"])

            if not ran:
                # Syntax fallback when external tools are absent
                rc, out, err = await _run(["python3", "-c", "import yaml, sys; yaml.safe_load(open(sys.argv[1]))", str(abs_path)])
                if rc == 0:
                    verified = True
                    results.append({"tool": "pyyaml", "returncode": 0, "output": "YAML syntax is valid"})
                elif rc > 0:
                    verified = True
                    passed = False
                    results.append({"tool": "pyyaml", "returncode": rc, "output": out or err or "Invalid YAML syntax"})

        # Dockerfile
        elif os.path.basename(req.path) == "Dockerfile" or forced == "hadolint":
            await _lint_step("hadolint", [])

        # Audio / Video
        # A media file is verified by sniffing its actual container bytes and
        # checking them against the declared extension + structural playability
        # (magic-byte check, never trusts the name or the generator's claim).
        # This catches "generated" files that are really HTML error pages,
        # empty files, or .wav-named MP3s. The sniffer is the checker: it always
        # runs, so this branch never reports an UNVERIFIED pass.
        elif ext in MEDIA_EXTS or forced == "media":
            try:
                size = os.path.getsize(abs_path)
                if size > MAX_MEDIA_VALIDATION_BYTES:
                    results.append({
                        "tool": "media-sniffer", "returncode": 1,
                        "output": f"media file too large to validate ({size} bytes)",
                    })
                    passed = False
                elif size == 0:
                    results.append({"tool": "media-sniffer", "returncode": 1, "output": "media file is empty"})
                    passed = False
                else:
                    with open(abs_path, "rb") as _mf:
                        _media_data = _mf.read(MAX_MEDIA_VALIDATION_BYTES + 1)
                    _mv = validate_media_bytes(_media_data, req.path)
                    if _mv["valid"]:
                        results.append({
                            "tool": "media-sniffer", "returncode": 0,
                            "output": f"VALID {(_mv['format'] or '?').upper()} ({size} bytes), matches declared {ext} and is structurally playable",
                        })
                    else:
                        results.append({
                            "tool": "media-sniffer", "returncode": 1,
                            "output": f"INVALID: {('; '.join(_mv['issues'])) or 'unrecognized content'}",
                        })
                        passed = False
                verified = True
            except OSError as _me:
                results.append({"tool": "media-sniffer", "returncode": 1, "output": f"cannot read media file: {_me}"})
                passed = False
                verified = True

        else:
            return _ok(f"No linter configured for {ext} files; skipping.", {"path": req.path, "skipped": True})

        summary = "PASSED" if passed else "ISSUES_FOUND"
        if not verified:
            # Every configured checker was missing in the sandbox; the code was
            # NEVER actually checked. Surface this loudly so the model can't read
            # "clean" and trust it. This is the root-cause fix for error-ridden
            # code passing review.
            summary = "UNVERIFIED"
            prefix = "Lint ran but NO checker executed (tools missing in sandbox). "
        else:
            prefix = ""
        detail = "\n".join(f"[{r['tool']}] rc={r.get('returncode')} {'[SKIPPED]' if r.get('skipped') else ''}\n{r['output']}" for r in results)
        msg = f"{prefix}Lint {summary} for {req.path}:\n{detail}"
        # Return SUCCESS regardless of lint outcome; lint findings are diagnostic results,
        # not tool failures. The LLM inspects `passed`/`verified` in the detail to decide
        # next steps. Using "issues found" instead of "failed" avoids triggering the
        # mission failure detector. `verified` lets run_post_write_lint flag untrusted passes.
        return _ok(msg, {"path": req.path, "passed": passed, "verified": verified, "results": results})

    except Exception as e:
        log.error(f"Workspace lint failed: {e}")
        return _fail(str(e))


_SECRET_BASENAMES = {".env"}
_SECRET_GLOBS = (".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*id_rsa*", "*id_ed25519*")


def _is_secret_path(path: str) -> bool:
    base = os.path.basename((path or "").replace("\\", "/")).lower()
    if base in _SECRET_BASENAMES:
        return True
    import fnmatch
    return any(fnmatch.fnmatch(base, pat) for pat in _SECRET_GLOBS)


def _is_workspace_readable_by(ws: dict, user: str) -> bool:
    """Strict same-owner-or-shared check. Never allows another user's private workspace."""
    if not user:
        return False
    owner_user = ws.get("owner_user")
    access_policy = ws.get("access_policy") or "authenticated"
    # Admin-only workspaces are not readable cross-workspace unless same owner.
    if access_policy == "admin_only" and owner_user != user:
        return False
    if owner_user == user:
        return True
    if owner_user == "default":
        return True
    if not owner_user and access_policy == "authenticated":
        return True
    # Explicit shared_with support if present.
    shared_with = ws.get("shared_with")
    return bool(isinstance(shared_with, (list, tuple, set)) and user in shared_with)


def _browse_user_context(req: WorkspaceBrowseRequest) -> dict:
    ctx = getattr(req, "user_context", None)
    if hasattr(ctx, "model_dump"):
        ctx = ctx.model_dump()
    elif hasattr(ctx, "dict"):
        ctx = ctx.dict()
    if not isinstance(ctx, dict):
        ctx = {}
    # Cross-workspace enforcement: never use admin privileges for this tool.
    ctx = {**ctx}
    ctx["is_admin"] = False
    ctx["user"] = str(ctx.get("user") or "").strip()
    return ctx


def _strip_leading_dot_slash(path: str) -> str:
    clean = str(path or "").strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    return clean.lstrip("/")


async def _ws_runtime_json(method: str, path: str, *, json_body: dict | None = None, params: dict | None = None) -> tuple[int, dict]:
    import aiohttp
    url = f"{WORKSPACE_RUNTIME_SVC_URL}{path}"
    headers = {"X-Internal-Secret": INTERNAL_SECRET}
    timeout = aiohttp.ClientTimeout(total=15.0)
    async with aiohttp.ClientSession(timeout=timeout) as client:
        req_fn = client.get if method.upper() == "GET" else client.post
        kwargs = {"headers": headers}
        if params is not None:
            kwargs["params"] = params
        if json_body is not None:
            kwargs["json"] = json_body
        async with req_fn(url, **kwargs) as resp:
            try:
                data = await resp.json()
            except Exception:
                text = await resp.text()
                data = {"status": "ERROR", "message": text}
            if not isinstance(data, dict):
                data = {"status": "ERROR", "message": str(data)}
            return resp.status, data


async def handle_workspace_browse(req: WorkspaceBrowseRequest) -> ExecutionResult:
    try:
        action = (req.action or "list_workspaces").strip().lower()
        user_ctx = _browse_user_context(req)
        user = str(user_ctx.get("user") or "").strip()
        if not user:
            return _fail("Access denied: authenticated user is required to browse workspaces.")

        if action == "list_workspaces":
            status, data = await _ws_runtime_json("GET", "/workspaces", params={"rag_user": user})
            if status != 200:
                return _fail(f"Failed to list workspaces: {data.get('detail') or data.get('message') or status}")
            workspaces = data.get("workspaces") or []
            visible = []
            for ws in workspaces:
                if not isinstance(ws, dict):
                    continue
                if _is_workspace_readable_by(ws, user):
                    visible.append({
                        "id": ws.get("id"),
                        "display_name": ws.get("display_name"),
                        "owner_user": ws.get("owner_user"),
                        "access_policy": ws.get("access_policy"),
                        "scope": ws.get("scope"),
                        "is_shared": bool(ws.get("owner_user") == "default" or (not ws.get("owner_user") and ws.get("access_policy") == "authenticated")),
                    })
            return _ok(f"Found {len(visible)} accessible workspace(s).", {"workspaces": visible})

        target_ws = (req.target_workspace_id or "").strip()
        if not target_ws:
            return _fail("target_workspace_id is required for this action")

        # Resolve target workspace and enforce ownership/sharing before any file op.
        status, resolved = await _ws_runtime_json(
            "POST", "/workspace/resolve",
            json_body={"workspace_id": target_ws, "user_context": user_ctx},
        )
        if status != 200 or resolved.get("status") != "SUCCESS":
            return _fail(f"Cannot access workspace '{target_ws}': {resolved.get('detail') or resolved.get('message') or status}")
        ws_meta = resolved.get("workspace") or {}
        if not _is_workspace_readable_by(ws_meta, user):
            return _fail(
                f"Access denied: workspace '{target_ws}' is not owned by '{user}' and is not shared.",
                {"workspace_id": target_ws, "owner_user": ws_meta.get("owner_user")},
            )

        safe_target = ws_meta.get("id") or target_ws

        if action == "list_files":
            rel_path = (req.path or ".").strip() or "."
            if _is_secret_path(rel_path):
                return _fail(f"Access denied: '{rel_path}' is a protected secret path.")
            status, data = await _ws_runtime_json(
                "POST", "/files/list",
                json_body={
                    "workspace_id": safe_target,
                    "user_context": user_ctx,
                    "relative_path": rel_path,
                    "recursive": bool(req.recursive),
                    "max_depth": int(req.max_depth or 3),
                    "max_entries": 500,
                    "include_dirs": True,
                },
            )
            if status != 200:
                return _fail(f"Failed to list files in '{safe_target}': {data.get('detail') or data.get('message') or status}")
            entries = data.get("entries") or []
            # Filter secret paths from listing
            filtered = []
            for e in entries:
                if not isinstance(e, dict):
                    continue
                p = str(e.get("path") or e.get("relative_path") or "")
                if _is_secret_path(p):
                    continue
                filtered.append(e)
            return _ok(
                f"Listed {len(filtered)} entrie(s) in {safe_target}:{rel_path}.",
                {"workspace_id": safe_target, "path": rel_path, "entries": filtered, "truncated": bool(data.get("truncated"))},
            )

        if action == "read_file":
            rel_path = (req.path or "").strip()
            if not rel_path or rel_path == ".":
                return _fail("path (file_path) is required for read_file")
            if _is_secret_path(rel_path):
                return _fail(f"Access denied: '{rel_path}' is a protected secret path.")
            max_bytes = 256 * 1024
            status, data = await _ws_runtime_json(
                "POST", "/files/read",
                json_body={
                    "workspace_id": safe_target,
                    "user_context": user_ctx,
                    "relative_path": rel_path,
                    "max_bytes": max_bytes,
                },
            )
            if status != 200 or data.get("status") != "SUCCESS":
                return _fail(f"Failed to read '{rel_path}' in '{safe_target}': {data.get('detail') or data.get('message') or status}")
            content = str(data.get("content") or "")
            lines = content.splitlines()
            total_lines = len(lines)
            start = max(0, int(req.offset_lines or 0))
            end = min(total_lines, start + int(req.limit_lines or 200))
            sliced = "\n".join(lines[start:end])
            truncated = bool(data.get("truncated")) or end < total_lines
            clean_path = _strip_leading_dot_slash(rel_path)
            return _ok(
                f"Read {end - start} line(s) from {safe_target}:{clean_path}.",
                {
                    "workspace_id": safe_target,
                    "file_path": clean_path,
                    "content": sliced,
                    "total_lines": total_lines,
                    "offset_lines": start,
                    "limit_lines": int(req.limit_lines or 200),
                    "truncated": truncated,
                    "source_uri": f"workspace://{safe_target}/{clean_path}",
                },
            )

        if action == "search":
            query = (req.query or "").strip()
            if not query:
                return _fail("query is required for search")
            rel_path = (req.path or ".").strip() or "."
            if _is_secret_path(rel_path):
                return _fail(f"Access denied: '{rel_path}' is a protected secret path.")
            # Recursive list, then name/content search.
            status, data = await _ws_runtime_json(
                "POST", "/files/list",
                json_body={
                    "workspace_id": safe_target,
                    "user_context": user_ctx,
                    "relative_path": rel_path,
                    "recursive": True,
                    "max_depth": int(req.max_depth or 5),
                    "max_entries": 500,
                    "include_dirs": False,
                },
            )
            if status != 200:
                return _fail(f"Failed to search '{safe_target}': {data.get('detail') or data.get('message') or status}")
            entries = data.get("entries") or []
            q_lower = query.lower()
            matches = []
            for e in entries:
                if not isinstance(e, dict):
                    continue
                p = str(e.get("path") or e.get("relative_path") or "")
                if not p or _is_secret_path(p):
                    continue
                name_match = q_lower in os.path.basename(p).lower() or q_lower in p.lower()
                content_matches = []
                # Only content-search small-ish text-like files
                ext = os.path.splitext(p)[1].lower()
                text_exts = {".py", ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".sh", ".rst", ".ini", ".cfg", ".xml", ".csv"}
                if ext in text_exts or not ext:
                    r_status, r_data = await _ws_runtime_json(
                        "POST", "/files/read",
                        json_body={
                            "workspace_id": safe_target,
                            "user_context": user_ctx,
                            "relative_path": p,
                            "max_bytes": 64 * 1024,
                        },
                    )
                    if r_status == 200 and r_data.get("status") == "SUCCESS":
                        file_text = str(r_data.get("content") or "")
                        for i, line in enumerate(file_text.splitlines(), 1):
                            if q_lower in line.lower():
                                content_matches.append({"line": i, "text": line[:300]})
                                if len(content_matches) >= 5:
                                    break
                if name_match or content_matches:
                    matches.append({
                        "path": p,
                        "name_match": name_match,
                        "matches": content_matches[:5],
                    })
                if len(matches) >= 50:
                    break
            return _ok(
                f"Found {len(matches)} match(es) for '{query}' in {safe_target}.",
                {"workspace_id": safe_target, "query": query, "matches": matches},
            )

        return _fail(f"Unknown action '{action}'. Supported: list_workspaces, list_files, read_file, search")
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Workspace browse failed: {e}")
        return _fail(str(e))
