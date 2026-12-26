"""Documents writing help: one route over the shared improve_text.

``POST /api/documents/improve`` improves the marked text, or the paragraph the
cursor sits in, of a Workspaces document. It is the exact same behaviour as
``POST /api/mail/improve`` - both call :func:`services.gateway.writing_help.improve_text`
so there is only one version of the rules. The household's local language
model only; text is never logged or stored; nothing changes in the document
by itself, the person takes or leaves each change in the editor.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request

from services.gateway.writing_help import get_active_writing_voice, improve_text

log = logging.getLogger("gateway.writing_help_routes")

router = APIRouter(prefix="/api/documents", tags=["documents"])


@router.post("/improve")
async def documents_improve(request: Request):
    """Improve the caller's selected text or cursor paragraph.

    Long texts are improved paragraph by paragraph; a paragraph whose answer
    would change a name, number, date or link keeps the writer's original
    words and is reported in ``notes``.
    """
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")

    from services.gateway import main as gateway

    ident = await gateway._acting_identity(request)
    if not ident:
        raise HTTPException(status_code=401, detail="Authentication required")
    style_voice = await get_active_writing_voice(str(ident.get("user") or ""))

    return await improve_text(payload.get("text", ""), source="shared-llm/documents", by_paragraph=True, style_voice=style_voice)
