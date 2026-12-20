"""HTTP API for the Curator Operator chat (Curator UI chat slice backend).

All endpoints are admin-gated and backed by ``services.gateway.curator_operator``
(see ``docs/CURATOR_OPERATOR_BACKEND.md`` for the request/response contract the
Curator page UI consumes). Error mapping:

- ``OperatorError`` -> 400 (caller-fixable request problem)
- ``ConfirmationRequired`` -> 409 with the pending confirmation record
- ``AllModelsFailedError`` -> 503 (no eligible model could serve the turn)
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from services.gateway import curator_operator as operator

log = logging.getLogger("gateway.curator_operator")

router = APIRouter()


async def _admin(request: Request) -> str:
    from services.gateway.main import _require_admin

    return await _require_admin(request)


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="request body must be JSON") from exc
    return body if isinstance(body, dict) else {}


async def _llm_settings() -> dict[str, Any]:
    from services.gateway.orchestrator import get_llm_settings

    return await get_llm_settings()


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, operator.ConfirmationRequired):
        return HTTPException(status_code=409, detail={"error": "confirmation_required", "confirmation": exc.confirmation})
    if isinstance(exc, operator.OperatorError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, operator.AllModelsFailedError):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


# --------------------------------------------------------------------------- #
# Sessions + messages
# --------------------------------------------------------------------------- #


@router.get("/api/curator-operator/session")
async def get_operator_session(request: Request):
    """Return the latest operator session, creating one when none exists."""
    admin = await _admin(request)
    try:
        session = await operator.latest_session()
        if not session:
            session = await operator.create_session(user=admin or "operator", title="Curator operator")
    except Exception as exc:
        raise _http_error(exc) from exc
    return {"session": session}


@router.get("/api/curator-operator/chats")
async def list_operator_chats(request: Request, limit: int = Query(50, ge=1, le=200)):
    """List operator chat sessions (newest first)."""
    await _admin(request)
    try:
        return {"chats": await operator.list_sessions(limit=limit)}
    except Exception as exc:
        raise _http_error(exc) from exc


@router.get("/api/curator-operator/chats/{session_id}/messages")
async def list_operator_messages(
    request: Request,
    session_id: str,
    limit: int = Query(50, ge=1, le=200),
    before: float | None = Query(None),
):
    """Paged message history for one operator chat (newest last)."""
    await _admin(request)
    try:
        return {"messages": await operator.list_messages(session_id, limit=limit, before_ts=before)}
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/api/curator-operator/chats/{session_id}/messages")
async def post_operator_message(request: Request, session_id: str):
    """Append a user message (delivery queue/steer/follow_up) to a chat."""
    admin = await _admin(request)
    body = await _json_body(request)
    content = str(body.get("content", "") or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="content is required")
    delivery = str(body.get("delivery", "queue") or "queue")
    try:
        message = await operator.append_message(session_id, "user", content, delivery=delivery, meta={"user": admin})
    except Exception as exc:
        raise _http_error(exc) from exc
    return {"message": message}


# --------------------------------------------------------------------------- #
# Models: live discovery + policy + per-session override
# --------------------------------------------------------------------------- #


@router.get("/api/curator-operator/models")
async def list_operator_models(request: Request, session_id: str = Query("")):
    """Live model discovery plus the resolved eligible list and policy chain."""
    await _admin(request)
    settings = await _llm_settings()
    try:
        runtime_policy = await operator.load_runtime_policy()
        policy = operator.effective_policy(settings, runtime_policy)
        candidates = await operator.discover_models(settings, allow_remote=bool(policy.get("allow_remote")))
        override = (await operator.session_model_override(session_id))[0] if session_id else ""
        primary, chain, reason = operator.resolve_model_chain(
            candidates,
            session_override=override,
            admin_default=policy.get("default_model") or None,
            admin_order=policy.get("model_order") or [],
            allow_remote=bool(policy.get("allow_remote")),
            min_context=int(policy.get("min_context") or 0),
        )
    except Exception as exc:
        raise _http_error(exc) from exc
    return {
        "discovered": [asdict(c) for c in candidates],
        "eligible": [asdict(c) for c in chain],
        "policy": policy,
        "resolved": primary.name if primary else "",
        "selection_reason": reason,
    }


@router.post("/api/curator-operator/models/override")
async def set_operator_model_override(request: Request):
    """Set a per-session model override (must come from the live eligible list)."""
    await _admin(request)
    body = await _json_body(request)
    session_id = str(body.get("session_id", "") or "").strip()
    model = str(body.get("model", "") or "").strip()
    provider = str(body.get("provider", "") or "").strip()
    try:
        settings = await _llm_settings()
        runtime_policy = await operator.load_runtime_policy()
        policy = operator.effective_policy(settings, runtime_policy)
        candidates = await operator.discover_models(settings, allow_remote=bool(policy.get("allow_remote")))
        eligible = operator.filter_eligible(
            candidates,
            min_context=int(policy.get("min_context") or 0),
            allow_remote=bool(policy.get("allow_remote")),
        )
        matches = [c for c in eligible if c.name == model and (not provider or c.provider == provider)]
        if not matches:
            raise operator.OperatorError(f"Model {model!r} is not in the live eligible list; choose one from GET /api/curator-operator/models.")
        record = await operator.set_session_model_override(session_id, model, matches[0].provider)
    except operator.OperatorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise _http_error(exc) from exc
    return {"session": record}


# --------------------------------------------------------------------------- #
# Tools: schema + execution + confirmations
# --------------------------------------------------------------------------- #


@router.get("/api/curator-operator/tools")
async def list_operator_tools(request: Request):
    """Tool schema (name/description/args/policy) plus the effective policy list."""
    await _admin(request)
    settings = await _llm_settings()
    runtime_policy = await operator.load_runtime_policy()
    tools = []
    for name, spec in operator.TOOL_SCHEMA.items():
        tools.append(
            {
                "name": spec.name,
                "description": spec.description,
                "policy": operator.tool_policy(name, settings, runtime_policy),
                "args": spec.args,
                "required": list(spec.required),
            }
        )
    return {"tools": tools}


@router.post("/api/curator-operator/tools/{tool_name}")
async def call_operator_tool(request: Request, tool_name: str):
    """Execute one tool call (confirmation-gated for risky tools)."""
    admin = await _admin(request)
    body = await _json_body(request)
    args = body.get("args") if isinstance(body.get("args"), dict) else {}
    session_id = str(body.get("session_id", "") or "")
    model = str(body.get("model", "") or "")
    provider = str(body.get("provider", "") or "")
    try:
        return await operator.execute_tool(
            tool_name, args, user=admin or "operator", session_id=session_id, model=model, provider=provider, settings=await _llm_settings()
        )
    except operator.ConfirmationRequired as exc:
        raise HTTPException(status_code=409, detail={"error": "confirmation_required", "confirmation": exc.confirmation}) from exc
    except operator.OperatorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - defensive
        raise _http_error(exc) from exc


@router.post("/api/curator-operator/confirmations")
async def create_operator_confirmation(request: Request):
    """Pre-create a pending confirmation so a human can review before execution."""
    admin = await _admin(request)
    body = await _json_body(request)
    try:
        record = await operator.create_confirmation(
            str(body.get("tool_name", "") or ""),
            body.get("args") if isinstance(body.get("args"), dict) else {},
            user=admin or "operator",
            session_id=str(body.get("session_id", "") or ""),
            reason=str(body.get("reason", "") or ""),
        )
    except operator.OperatorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise _http_error(exc) from exc
    return {"confirmation": record}


@router.get("/api/curator-operator/confirmations")
async def list_operator_confirmations(request: Request, status: str = Query("")):
    """List confirmation records (optionally filtered by status)."""
    await _admin(request)
    try:
        return {"confirmations": await operator.list_confirmations(status=status)}
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/api/curator-operator/confirmations/{confirmation_id}/decision")
async def decide_operator_confirmation(request: Request, confirmation_id: str):
    """Record the human approve/reject decision on a pending confirmation."""
    admin = await _admin(request)
    body = await _json_body(request)
    decision = str(body.get("decision", "") or "").strip().lower()
    note = str(body.get("note", "") or "")
    try:
        record = await operator.decide_confirmation(confirmation_id, decision, decided_by=admin or "operator", note=note)
    except operator.OperatorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise _http_error(exc) from exc
    return {"confirmation": record}


# --------------------------------------------------------------------------- #
# Turns: resolve model, run inference, log resolution
# --------------------------------------------------------------------------- #


@router.post("/api/curator-operator/turn")
async def run_operator_turn(request: Request):
    """Run one operator chat turn with dynamic model selection and fallback."""
    admin = await _admin(request)
    body = await _json_body(request)
    session_id = str(body.get("session_id", "") or "").strip()
    prompt = str(body.get("prompt", "") or "").strip()
    try:
        return await operator.run_turn(session_id, user=admin or "operator", settings=await _llm_settings(), prompt=prompt or None)
    except operator.ConfirmationRequired as exc:
        raise HTTPException(status_code=409, detail={"error": "confirmation_required", "confirmation": exc.confirmation}) from exc
    except operator.OperatorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except operator.AllModelsFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - defensive
        raise _http_error(exc) from exc
