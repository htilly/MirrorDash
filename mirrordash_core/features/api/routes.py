# SPDX-License-Identifier: AGPL-3.0-only

import datetime
import logging
import secrets

from fastapi import APIRouter, Depends, Request

from mirrordash_core.admin import events_header, require_api_key, templates, token_hash
from mirrordash_core.config import load_config, save_config

logger = logging.getLogger("mirrordash.core.api")
router = APIRouter(prefix="/admin")


def _api_access_card(request: Request, new_token: str = "", message: str = ""):
    created = load_config().get("api_token", {}).get("created", "")
    return templates.TemplateResponse(
        request=request, name="admin_api_access.html",
        context={"created": created, "new_token": new_token},
        headers=events_header(**{"md-notify": {"message": message, "kind": "success"}}) if message else None,
    )


@router.get("/panels/system/api-access", dependencies=[Depends(require_api_key)])
async def get_api_access_card(request: Request):
    return _api_access_card(request)


@router.post("/panels/system/api-token/create", dependencies=[Depends(require_api_key)])
async def create_api_token(request: Request):
    return _api_access_card(request, new_token=issue_api_token(), message="Token created.")


def issue_api_token() -> str:
    """A new token replaces the old one. Only its hash is kept, so it is shown this once."""
    token = secrets.token_urlsafe(32)
    config = load_config()
    config["api_token"] = {"hash": token_hash(token), "created": datetime.date.today().isoformat()}
    save_config(config)
    return token


def forget_api_token() -> None:
    config = load_config()
    config.pop("api_token", None)
    save_config(config)


@router.post("/panels/system/api-token/remove", dependencies=[Depends(require_api_key)])
async def remove_api_token(request: Request):
    forget_api_token()
    return _api_access_card(request, message="Token removed.")
