# SPDX-License-Identifier: AGPL-3.0-only
"""The GitHub card (Settings): save, check or remove the token in token.py."""

import asyncio
import datetime
import json
import urllib.error
import urllib.request

from fastapi import APIRouter, Depends, Form, Request

from mirrordash_core.admin import events_header, require_api_key, templates
from mirrordash_core.config import load_config, save_config
from mirrordash_core.github_token import API_HOST

router = APIRouter(prefix="/admin")
RATE_LIMIT_URL = API_HOST + "rate_limit"


def _rate_limit(token: str) -> dict:
    """GitHub's answer for the token: {"limit", "remaining", "reset"} of the core API. Asking costs nothing."""
    headers = {"User-Agent": "MirrorDash/1.0", "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(RATE_LIMIT_URL, headers=headers), timeout=8) as response:
        return json.loads(response.read().decode("utf-8"))["resources"]["core"]


async def check(token: str) -> tuple[dict | None, str]:
    """(the limit GitHub gives the token, or None; a message for the owner when it can't be read)."""
    try:
        return await asyncio.to_thread(_rate_limit, token), ""
    except urllib.error.HTTPError as e:
        return None, "GitHub refused the token: it is wrong or has expired." if e.code == 401 else f"GitHub answered {e.code}."
    except (OSError, ValueError, KeyError):
        return None, "GitHub didn't answer. Check the mirror's internet connection."


async def _card(request: Request, message: str = "", kind: str = "success"):
    saved = load_config().get("github", {})
    limit, problem = await check(saved.get("token", "")) if saved.get("token") else await check("")
    return templates.TemplateResponse(
        request=request, name="admin_github.html",
        context={"saved": saved.get("saved", ""), "has_token": bool(saved.get("token")), "limit": limit,
                 "problem": problem, "reset": datetime.datetime.fromtimestamp(limit["reset"]).strftime("%H:%M") if limit else ""},
        headers=events_header(**{"md-notify": {"message": message, "kind": kind}}) if message else None,
    )


async def save_token(token: str) -> tuple[dict | None, str]:
    """Save the token once GitHub takes it: check()'s answer."""
    limit, problem = await check(token)
    if limit is not None:
        config = load_config()
        config["github"] = {"token": token, "saved": datetime.date.today().isoformat()}
        save_config(config)
    return limit, problem


def forget_token() -> None:
    config = load_config()
    config.pop("github", None)
    save_config(config)


@router.get("/panels/system/github", dependencies=[Depends(require_api_key)])
async def get_github_card(request: Request):
    return await _card(request)


@router.post("/panels/system/github/save", dependencies=[Depends(require_api_key)])
async def save_github_token(request: Request, token: str = Form(...)):
    """Saved only once GitHub has taken it: a token typed wrong would otherwise make every check fail."""
    token = token.strip()
    if not token or len(token) > 255 or any(c.isspace() for c in token):
        return await _card(request, "That isn't a GitHub token.", "error")
    limit, problem = await save_token(token)
    if limit is None:
        return await _card(request, problem, "error")
    return await _card(request, f"Saved: {limit['limit']} requests an hour to GitHub.")


@router.post("/panels/system/github/remove", dependencies=[Depends(require_api_key)])
async def remove_github_token(request: Request):
    forget_token()
    return await _card(request, "The GitHub token is removed.")
