# SPDX-License-Identifier: AGPL-3.0-only
"""MCP tools for looking after the mirror: backups, saved logs and diagnostics, notifications and the
Dashboard's health."""

import asyncio
import shutil

from pydantic import Field

from mirrordash_core.features.mcp.file_links import new_link
from mirrordash_core.features.mcp.tools import Arguments, _as_a_job, tool


class File(Arguments):
    filename: str


# Backups

@tool(read_only=True)
async def list_backups(_: Arguments) -> list[dict]:
    """The backups saved on the mirror, newest first."""
    from mirrordash_core.features.backup.service import list_backups as saved
    return (await saved())["backups"]


class NewBackup(Arguments):
    password: str | None = Field(None, description="Encrypts it (8 characters or more), and takes the logins and "
                                                   "Wi-Fi networks with it")


@tool(NewBackup)
async def create_backup(arguments: NewBackup) -> dict:
    """Make a backup of the mirror."""
    from mirrordash_core.admin import MIN_PASSWORD
    from mirrordash_core.features.backup.service import create_backup as create
    if arguments.password is not None and len(arguments.password) < MIN_PASSWORD:
        raise ValueError(f"A backup's password is at least {MIN_PASSWORD} characters.")
    return await create(arguments.password)


@tool(File, destructive=True)
async def delete_backup(arguments: File) -> dict:
    """Delete a saved backup. It can't be undone."""
    from mirrordash_core.features.backup.service import delete_backup as delete
    await delete(arguments.filename)
    return {"deleted": arguments.filename}


@tool(File)
async def get_backup_download_link(arguments: File) -> dict:
    """A one-time link that downloads a backup (never an automatic one: its passwords aren't encrypted)."""
    from mirrordash_core.features.backup.service import backup_file, downloadable
    if not downloadable(arguments.filename):
        raise ValueError("An automatic backup can't be downloaded; create_backup makes one that can.")
    backup_file(arguments.filename)  # one that isn't there is said now
    return new_link("backup_download", filename=arguments.filename)


@tool()
async def get_backup_upload_link(_: Arguments) -> dict:
    """A one-time link to upload a .mirror backup from elsewhere: POST it as the multipart field "file", then
    restore_backup without a filename."""
    return new_link("backup_upload")


class Restore(Arguments):
    filename: str | None = Field(None, description="A saved backup; nothing: the one just uploaded")
    password: str | None = None


@tool(Restore, destructive=True)
async def restore_backup(arguments: Restore) -> dict:
    """Restore a backup over the mirror's settings and modules, then it restarts; a few minutes. Ask the owner
    first. An encrypted backup needs its password."""
    from mirrordash_core.features.backup import service
    from mirrordash_core.features.backup.archive import read_manifest
    if arguments.filename:
        await asyncio.to_thread(shutil.copy, service.backup_file(arguments.filename), service.temp_upload())
    if await read_manifest(service.temp_upload(), arguments.password) is None:
        raise ValueError("This backup is encrypted: give its password.")
    await _as_a_job(lambda: service.restore_backup(password=arguments.password))
    return {"restored": True}


# Logs

@tool(read_only=True)
async def list_saved_logs(_: Arguments) -> list[dict]:
    """The logs saved when something failed (an update, the Wi-Fi, the storage), newest first."""
    from mirrordash_core.features.logs.saved import saved_logs
    return saved_logs()


@tool(File, read_only=True)
async def get_saved_log(arguments: File) -> str:
    """What a saved log says."""
    from mirrordash_core.features.logs.saved import saved_log_file
    return saved_log_file(arguments.filename).read_text(encoding="utf-8", errors="ignore")


class Delete(Arguments):
    filename: str | None = Field(None, description="One saved log; nothing: all of them")


@tool(Delete, destructive=True)
async def delete_saved_logs(arguments: Delete) -> dict:
    """Delete saved logs."""
    from mirrordash_core.features.logs.saved import delete_saved_logs as delete
    delete(arguments.filename)
    return {"deleted": arguments.filename or "all"}


@tool(read_only=True)
async def get_diagnostics(_: Arguments) -> str:
    """The diagnostics report: the module sandbox's checks and the latest app and module logs."""
    from mirrordash_core.features.logs.diagnostics import report
    from mirrordash_core.features.logs.routes import get_logs
    return await report((await get_logs("system", 300))["logs"], (await get_logs("modules", 300))["logs"])


# Notifications and health

@tool(read_only=True)
async def list_notifications(_: Arguments) -> list[dict]:
    """The admin page's bell: the notifications, newest first."""
    from mirrordash_core import notifications
    return notifications.items()


class Read(Arguments):
    id: str | None = Field(None, description="One notification; nothing: all of them")


@tool(Read)
async def mark_notifications_read(arguments: Read) -> dict:
    """Mark notifications read."""
    from mirrordash_core import notifications
    notifications.mark_read(arguments.id)
    return {"read": arguments.id or "all"}


@tool(read_only=True)
async def get_health(_: Arguments) -> dict:
    """The Dashboard: disk, memory, CPU, clock sync, network, undervoltage, modules paused for crashing and
    where each module instance sits on the screen."""
    from mirrordash_core.config import load_config
    from mirrordash_core.features.dashboard import telemetry
    from mirrordash_core.features.modules import guard
    from mirrordash_core.features.modules.client import module_host
    from mirrordash_core.features.modules.service import screen_layout
    from mirrordash_core.features.wifi.network import get_wifi_info
    from mirrordash_core.host import get_disk_usage
    disk, synchronized, network, undervoltage = await asyncio.gather(
        get_disk_usage(), telemetry.get_ntp_status(), get_wifi_info(), telemetry.get_undervoltage_detected())
    return {"disk": disk, "ram": telemetry.get_ram_usage(), "cpu_load": telemetry.get_cpu_load(),
            "cpu_temperature": telemetry.get_cpu_temperature(), "uptime": telemetry.get_uptime_string(),
            "clock_synchronized": synchronized, "network": network, "undervoltage": undervoltage,
            "modules_paused": sorted(module_host.paused), "screen_guard": guard.banner(load_config()),
            "sandbox_open": module_host.sandbox_open, "screen_layout": screen_layout()}


@tool()
async def resume_modules(_: Arguments) -> dict:
    """Start and show again the modules paused for crashing (get_health: modules_paused, screen_guard)."""
    from mirrordash_core.features.modules import guard
    from mirrordash_core.features.modules.client import module_host
    await module_host.resume()
    await guard.show_again()
    return {"resumed": True}
