# SPDX-License-Identifier: AGPL-3.0-only
"""One-time links for the bytes a tool call can't carry: a module's photo, a backup up or down. A tool makes
one, the assistant (curl) uses it once within ten minutes; knowing the link is the permission, so it is as
long as a token and nothing else opens it.

ponytail: kept in memory, a restart forgets them (ask for a new one)."""

import asyncio
import secrets
import shutil
import time

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import FileResponse

router = APIRouter()

LINK_SECONDS = 600
_links: dict[str, tuple[float, str, dict]] = {}  # token -> (expires, kind, what it is for)


def new_link(kind: str, **target) -> dict:
    """{"path", "method", "expires_in_seconds"} of a new link."""
    now = time.monotonic()
    for token in [token for token, link in _links.items() if link[0] < now]:
        del _links[token]
    token = secrets.token_urlsafe(32)
    _links[token] = (now + LINK_SECONDS, kind, target)
    return {"path": f"/mcp/transfer/{token}", "method": "GET" if kind == "backup_download" else "POST",
            "expires_in_seconds": LINK_SECONDS, "note": "On the same address as /mcp. Works once."}


def _take(token: str, *kinds: str) -> tuple[str, dict]:
    link = _links.get(token)
    if not link or link[1] not in kinds or link[0] < time.monotonic():
        raise HTTPException(status_code=404, detail="No such link: it is used up, too old, or not for this")
    del _links[token]
    return link[1], link[2]


@router.get("/mcp/transfer/{token}")
async def download(token: str):
    from mirrordash_core.features.backup.service import backup_file
    _, target = _take(token, "backup_download")
    return FileResponse(backup_file(target["filename"]), filename=target["filename"],
                        media_type="application/octet-stream")


@router.post("/mcp/transfer/{token}")
async def upload(token: str, file: UploadFile):
    kind, target = _take(token, "module_file", "backup_upload")
    if kind == "module_file":
        from mirrordash_core.features.modules.files import upload_file
        return await upload_file(target["instance"], target["setting"], file, None)
    from mirrordash_core.features.backup.service import temp_upload

    def save():  # megabytes: written off the event loop, which serves the mirror meanwhile
        with open(temp_upload(), "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
    await asyncio.to_thread(save)
    return {"uploaded": True, "next": "restore_backup without a filename"}
