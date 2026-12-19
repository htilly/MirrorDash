# SPDX-License-Identifier: AGPL-3.0-only
"""The Hardware tab's Camera card (ARCHITECTURE #71): the camera on or off, and the people it knows."""

from fastapi import APIRouter, Depends, Request

from mirrordash_core.admin import events_header, require_api_key, templates
from mirrordash_core.features.camera.link import camera_enabled, camera_link

router = APIRouter(prefix="/admin")

NAME_MAX = 40  # the camera service checks names (mirrordash_camera.py, check_name); this is the field's limit


def _camera_card(request: Request, message: str = "", kind: str = "success"):
    return templates.TemplateResponse(
        request=request, name="admin_camera.html",
        context={"enabled": camera_enabled(), "link": camera_link, "name_max": NAME_MAX},
        headers=events_header(**{"md-notify": {"message": message, "kind": kind}}) if message else None,
    )


@router.get("/panels/system/camera", dependencies=[Depends(require_api_key)])
async def get_camera_card(request: Request):
    return _camera_card(request)


@router.post("/panels/system/camera/on", dependencies=[Depends(require_api_key)])
async def camera_on(request: Request):
    if await camera_link.turn_on():
        return _camera_card(request, "The camera is on.")
    return _camera_card(request, "The camera didn't start. The Logs tab has the details.", "error")


@router.post("/panels/system/camera/off", dependencies=[Depends(require_api_key)])
async def camera_off(request: Request):
    await camera_link.turn_off()
    return _camera_card(request, "The camera is off.")


@router.post("/panels/system/camera/people/add", dependencies=[Depends(require_api_key)])
async def add_person(request: Request):
    name = str((await request.form(max_files=0)).get("name", "")).strip()
    if error := await camera_link.enroll(name):
        return _camera_card(request, error, "error")
    return _camera_card(request, f"{name} was added.")


@router.post("/panels/system/camera/people/remove", dependencies=[Depends(require_api_key)])
async def remove_person(request: Request):
    name = (await request.form(max_files=0)).get("name")
    if name in camera_link.people:
        await camera_link.forget(name)
        camera_link.people = [person for person in camera_link.people if person != name]
    return _camera_card(request, f"{name} was removed.")
