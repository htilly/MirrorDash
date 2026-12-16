# SPDX-License-Identifier: AGPL-3.0-only
"""MCP tools for the rest of the Modules tab: order, permissions, finding new modules, a setting's choices,
previews and a module's files (file_links.py carries the bytes)."""

from typing import Literal

from pydantic import Field

from mirrordash_core.config import load_config
from mirrordash_core.features.mcp.file_links import new_link
from mirrordash_core.features.mcp.tools import (
    Arguments,
    Instance,
    _apply,
    _instance,
    _schema_of,
    tool,
)


class Move(Arguments):
    instance: str
    direction: Literal["up", "down"]


@tool(Move)
async def move_module_instance(arguments: Move) -> dict:
    """Move an instance one step up or down in the order of its band of the screen (top, middle or bottom): past the
    next one at its position, or past a wide card; a wide card goes past the whole row beside it. In the bottom band
    the first is lowest, so down moves it up the screen."""
    from mirrordash_core.features.modules.client import module_host
    from mirrordash_core.features.modules.service import move_instance
    _instance(load_config(), arguments.instance)
    moved = move_instance(arguments.instance, -1 if arguments.direction == "up" else 1)
    if moved:
        await module_host.reload_modules()
    return {"instance": arguments.instance, "moved": moved}


def _installed(module: str):
    from mirrordash_core.features.modules.module_files import find_entry_point
    entry_point = find_entry_point(module)
    if not entry_point:
        raise ValueError(f"No installed module {module!r}. list_installed_modules gives the ones there are.")
    return entry_point


class Permissions(Arguments):
    module: str = Field(description="An installed module's name (list_installed_modules)")
    scripts: bool | None = Field(None, description="Its card runs its scripts on the screen, where they can read "
                                                   "the other cards")
    auto_update: bool | None = Field(None, description="The nightly update may update it")
    test_versions: bool | None = Field(None, description="Its pre-releases are offered as updates")


@tool(Permissions, destructive=True)
async def set_module_permissions(arguments: Permissions) -> dict:
    """The owner's yes or no for a module: scripts, automatic updates, test versions. Ask the owner before
    allowing scripts. With only the module, says how they stand."""
    from mirrordash_core.event_bus import event_bus
    from mirrordash_core.features.modules import service
    from mirrordash_core.features.modules.client import module_host
    from mirrordash_core.features.modules.module_files import (
        scripts_allowed,
        site_name,
    )
    entry_point = _installed(arguments.module)
    name = site_name(entry_point)
    if not name:
        raise ValueError(f"{arguments.module} is part of MirrorDash itself: it has no permissions to set.")
    if arguments.auto_update is not None:
        service.allow_auto_update(name, arguments.auto_update)
    if arguments.test_versions is not None:
        service.allow_test_versions(name, arguments.test_versions)
        event_bus.publish("modules.test_versions", arguments.module)  # the kept update check was for the other one
    if arguments.scripts is not None:
        service.allow_scripts(name, arguments.scripts)
        await module_host.reload_modules()
    config = load_config()
    return {"module": arguments.module, "scripts": scripts_allowed(entry_point, config),
            "auto_update": name not in config.get("module_auto_update_off", []),
            "test_versions": name in config.get("module_test_versions", [])}


class Discover(Arguments):
    refresh: bool = Field(False, description="Scan PyPI and GitHub again instead of using the last scan")


@tool(Discover, read_only=True)
async def discover_modules(arguments: Discover) -> list[dict]:
    """Modules that can be installed (install_module takes install_name): the official ones and the
    community's, from PyPI and GitHub."""
    from mirrordash_core.features.modules import discover
    if arguments.refresh:
        await discover.scan_community_modules_now()
    return await discover.list_community_modules()


class Module(Arguments):
    module: str


@tool(Module, read_only=True)
async def get_module_notes(arguments: Module) -> dict:
    """An installed module's description from PyPI, where its release notes are."""
    from mirrordash_core.fetch import fetch_json_cached
    entry_point = _installed(arguments.module)
    package = entry_point.dist.name if entry_point.dist else arguments.module
    data = await fetch_json_cached(f"https://pypi.org/pypi/{package}/json")
    if not data:
        raise ValueError(f"PyPI has nothing about {package}.")
    info = data.get("info", {})
    return {"package": package, "latest": info.get("version"), "summary": info.get("summary"),
            "description": info.get("description")}


def _as_the_module_gets_them(instance: str, changes: dict) -> tuple[dict, dict]:
    """(an instance's settings with the unsaved changes and the shared ones filled in, its module's schema)."""
    from mirrordash_core.features.modules.shared_settings import with_shared
    config = load_config()
    saved = _instance(config, instance)
    schema = _schema_of(str(saved.get("module", instance)))
    saved.setdefault("module", instance)
    _apply(saved, changes, schema)
    return with_shared(saved, config, schema), schema


class Choices(Arguments):
    instance: str
    setting: str = Field(description="A list, search or fields setting (format in get_module_settings_schema)")
    list_setting: str | None = Field(None, description="When the setting is a field of a list: the list's name")
    row: int = Field(0, ge=0, le=999, description="With list_setting: the row, from 0")
    query: str = Field("", description="What to search for, for a search setting")
    unsaved: dict = Field(default_factory=dict, description="Settings not saved yet that the answer depends on "
                                                            "(an API key)")


@tool(Choices, read_only=True)
async def get_setting_choices(arguments: Choices) -> dict:
    """Ask a module what a setting can be: the choices of a list or search setting (save the id), or the
    boxes of a fields setting."""
    from mirrordash_core.features.modules.choice_field import choice_request
    from mirrordash_core.features.modules.client import module_host
    settings, schema = _as_the_module_gets_them(arguments.instance, arguments.unsaved)
    field = (f"modules[{arguments.instance}][{arguments.list_setting}][{arguments.row}][{arguments.setting}]"
             if arguments.list_setting else f"modules[{arguments.instance}][{arguments.setting}]")
    request = choice_request(field, schema, settings, arguments.query)  # ValueError: not such a setting
    answer = await module_host.choices(arguments.instance, settings, request)
    if "error" in answer:
        raise ValueError(answer["error"])
    return answer


class Preview(Arguments):
    instance: str
    settings: dict = Field(default_factory=dict, description="Changes to try, not saved")


@tool(Preview, read_only=True)
async def preview_module(arguments: Preview) -> dict:
    """The card's HTML as the module would render it with these settings, from its sample answers. Nothing is
    saved or shown on the mirror. html is null when the module ships no samples."""
    from mirrordash_core.features.modules.client import module_host
    settings, _ = _as_the_module_gets_them(arguments.instance, arguments.settings)
    return {"html": await module_host.preview(arguments.instance, settings)}


class FilesSetting(Instance):
    setting: str = Field(description="A setting of format files (get_module_settings_schema)")


@tool(FilesSetting, read_only=True)
async def list_module_files(arguments: FilesSetting) -> dict:
    """The files uploaded to a module instance's files setting, how many it takes and the room left."""
    from mirrordash_core.features.modules.files import get_files
    return await get_files(arguments.instance, arguments.setting)


@tool(FilesSetting)
async def get_module_upload_link(arguments: FilesSetting) -> dict:
    """A one-time link to upload one file to a files setting: POST it as the multipart field "file". An image
    must be a JPEG of at most 4096 px a side and 4 MB (shrink it to max_side from list_module_files first)."""
    from mirrordash_core.features.modules.files import files_setting
    files_setting(arguments.instance, arguments.setting)  # a wrong instance or setting is said now
    return new_link("module_file", instance=arguments.instance, setting=arguments.setting)


class OneFile(FilesSetting):
    name: str


@tool(OneFile, destructive=True)
async def delete_module_file(arguments: OneFile) -> dict:
    """Delete one uploaded file."""
    from mirrordash_core.features.modules.files import delete_file
    return await delete_file(arguments.instance, arguments.setting, arguments.name)
