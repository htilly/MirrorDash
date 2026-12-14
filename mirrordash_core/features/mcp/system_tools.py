# SPDX-License-Identifier: AGPL-3.0-only
"""MCP tools for the system: what Settings, Hardware, Power and Updates change, shutting down and the factory
reset."""

from typing import Literal

from pydantic import Field

from mirrordash_core.features.mcp.tools import Arguments, _as_a_job, tool


class On(Arguments):
    on: bool


@tool(read_only=True)
async def get_system_settings(_: Arguments) -> dict:
    """The system settings: rotation, resolution (and the ones the screen has), brightness, volume, SSH, the
    update switches, the screen's schedule, timeout, fade and TV control (display_control), USB, and developer
    logging."""
    from mirrordash_core.features.power.usb import usb_status
    from mirrordash_core.features.settings import dev_logging
    from mirrordash_core.features.settings.system_settings import (
        get_system_settings as read,
    )
    until = dev_logging.dev_logging_until()
    return {**await read(), "usb": await usb_status(),
            "dev_logging": {"available": dev_logging.dev_logging_available(), "until": until,
                            "saved_mb": dev_logging.saved_journal_mb()}}


class SystemChanges(Arguments):
    settings: dict = Field(description=(
        "Only the ones to change, as get_system_settings names them: rotation (normal, left, right, inverted), "
        "resolution, brightness, volume, ssh, prerelease, auto_update, auto_update_modules, auto_update_catch_up, "
        "display_control {mode: manual|interval|wake, cec, interval: {start, end} as HH:MM, wake: {timeout_minutes, "
        "extend, presence}, fade: {style, step_ms, duration_ms, start_delay_ms, fade_out}}. Turning ssh on needs "
        "pi_password too (8 characters or more)."))


@tool(SystemChanges, destructive=True)
async def update_system_settings(arguments: SystemChanges) -> dict:
    """Change system settings and apply them, checked as the admin page does. SSH opens the whole mirror to
    whoever has the password, and a rotation or resolution can leave the screen unreadable: ask the owner first."""
    from mirrordash_core.features.settings.system_settings import DEFAULTS
    from mirrordash_core.features.settings.system_settings import (
        update_system_settings as save,
    )
    if unknown := sorted(set(arguments.settings) - {*DEFAULTS, "display_control", "pi_password"}):
        raise ValueError(f"Not system settings: {', '.join(unknown)}.")
    await save(settings=arguments.settings)
    return {"changed": sorted(set(arguments.settings) - {"pi_password"})}


@tool(On)
async def set_usb(arguments: On) -> dict:
    """The USB ports on or off, now and at every start (only on the Pis that can: get_system_settings, usb)."""
    from mirrordash_core.features.power.usb import set_usb as apply
    await apply(arguments.on)
    return {"usb": "on" if arguments.on else "off"}


@tool()
async def reload_screen(_: Arguments) -> dict:
    """Reload the page on the mirror's screen."""
    from mirrordash_core.screen import manager
    await manager.broadcast({"action": "reload"})
    return {"reloading": "screen"}


@tool(destructive=True)
async def shutdown_mirror(_: Arguments) -> dict:
    """Shut the whole mirror down. It stays off until someone unplugs it and plugs it in again: ask first."""
    from mirrordash_core.host import poweroff_system, sudo_allowed
    if not await sudo_allowed("/usr/sbin/poweroff"):
        raise ValueError("This mirror's OS image is too old to shut down from here.")
    await poweroff_system(delay_sec=2.0)
    return {"shutting_down": True}


@tool(On)
async def set_dev_logging(arguments: On) -> dict:
    """Developer logging on (for 7 days, the system log saved on the card) or off."""
    from mirrordash_core.features.settings.dev_logging import set_dev_logging as apply
    await apply(arguments.on)
    return {"dev_logging": arguments.on}


@tool(destructive=True)
async def clear_dev_log(_: Arguments) -> dict:
    """Delete the system log developer logging saved (only while it is off)."""
    from mirrordash_core.features.settings.dev_logging import clear_saved_journal
    await clear_saved_journal()
    return {"cleared": True}


@tool(destructive=True)
async def rebuild_app(_: Arguments) -> dict:
    """Install MirrorDash and its modules again (for a broken installation), then the app restarts; several
    minutes."""
    from mirrordash_core.features.updates.service import rebuild_venv
    await _as_a_job(rebuild_venv)
    return {"reinstalled": True}


class Reset(Arguments):
    confirm: Literal["RESET"] = Field(description="Must be RESET, once the owner has said to reset the mirror")


@tool(Reset, destructive=True)
async def factory_reset(_: Reset) -> dict:
    """Delete everything of the owner's (settings, modules, backups, passwords, this MCP token) and restart the
    mirror as new. It can't be undone. Only when the owner asks for exactly this."""
    from mirrordash_core.features.settings.routes import reset_mirror
    await _as_a_job(reset_mirror)
    return {"reset": True}
