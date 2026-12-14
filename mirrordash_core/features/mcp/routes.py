# SPDX-License-Identifier: AGPL-3.0-only
"""MCP: an AI assistant (Claude and others) runs the mirror, at POST /mcp with a token of its own.

Off until a token is made on the MCP card (Settings). The token is not the API's: this one can change
everything the admin page can, SSH and the factory reset too (tools.py, *_tools.py), the API's only runs the screen, so a system that holds one
doesn't get the other."""

import datetime
import json
import secrets
import urllib.parse

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from mirrordash_core.admin import events_header, require_api_key, templates, token_hash
from mirrordash_core.config import load_config, save_config
from mirrordash_core.features.mcp import protocol

router = APIRouter()


def _token_fits(request: Request) -> bool:
    stored = load_config().get("mcp", {}).get("hash")
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return bool(stored) and scheme.lower() == "bearer" and secrets.compare_digest(token_hash(token.strip()), stored)


@router.post("/mcp")
async def mcp(request: Request):
    # A browser sends Origin: a web page that got the mirror's address must not talk to it (DNS rebinding).
    # An assistant's client sends none, or the mirror's own.
    origin = request.headers.get("origin")
    if origin and urllib.parse.urlsplit(origin).netloc != request.headers.get("host"):
        return JSONResponse({"detail": "Refused: the request came from another site"}, status_code=403)
    if not _token_fits(request):
        return JSONResponse({"detail": "Missing or wrong MCP token. Create one under Settings > MCP."},
                            status_code=401, headers={"WWW-Authenticate": "Bearer"})
    try:
        message = json.loads(await request.body())
    except ValueError:
        return JSONResponse(protocol._error(None, protocol.PARSE_ERROR, "Not JSON"), status_code=400)
    answer = await protocol.answer(message)
    return Response(status_code=202) if answer is None else JSONResponse(answer)


@router.get("/mcp")
async def mcp_has_no_stream():
    """A client asks for a stream of the server's own messages; this server has none to send."""
    return Response(status_code=405, headers={"Allow": "POST"})


def _mcp_card(request: Request, new_token: str = "", message: str = ""):
    created = load_config().get("mcp", {}).get("created", "")
    return templates.TemplateResponse(
        request=request, name="admin_mcp.html",
        context={"created": created, "new_token": new_token, "address": f"http://{request.headers.get('host', 'mirrordash.local')}/mcp"},
        headers=events_header(**{"md-notify": {"message": message, "kind": "success"}}) if message else None,
    )


@router.get("/admin/panels/system/mcp", dependencies=[Depends(require_api_key)])
async def get_mcp_card(request: Request):
    return _mcp_card(request)


@router.post("/admin/panels/system/mcp/create", dependencies=[Depends(require_api_key)])
async def create_mcp_token(request: Request):
    return _mcp_card(request, new_token=issue_mcp_token(), message="MCP is on.")


def issue_mcp_token() -> str:
    """A new token replaces the old one. Only its hash is kept, so it is shown this once."""
    token = secrets.token_urlsafe(32)
    config = load_config()
    config["mcp"] = {"hash": token_hash(token), "created": datetime.date.today().isoformat()}
    save_config(config)
    return token


def forget_mcp_token() -> None:
    config = load_config()
    config.pop("mcp", None)
    save_config(config)


@router.post("/admin/panels/system/mcp/remove", dependencies=[Depends(require_api_key)])
async def remove_mcp_token(request: Request):
    forget_mcp_token()
    return _mcp_card(request, message="MCP is off.")
