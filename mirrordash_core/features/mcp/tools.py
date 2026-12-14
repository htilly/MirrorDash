# SPDX-License-Identifier: AGPL-3.0-only
"""What an assistant can do with the mirror over MCP. Each tool is a function: its name is the tool's, its
docstring what the assistant reads, its one parameter a pydantic model that is both the input schema and
the check at the trust boundary. They call the same functions as the admin page, the API and MQTT.

Here: the screen, the modules, logs, updates and restarts. The rest of what the admin page does is in the
*_tools.py files beside this one, which register with tool() here (protocol.py imports them)."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from mirrordash_core.config import load_config, save_config
from mirrordash_core.features.api.api import Brightness, Screen
from mirrordash_core.forms import STANDARD_FIELDS


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt argument is said, not ignored


@dataclass(frozen=True)
class Tool:
    name: str
    text: str
    arguments: type[BaseModel]
    run: Callable[[BaseModel], Awaitable[object]]
    read_only: bool
    destructive: bool = False

    def description(self) -> dict:
        return {"name": self.name, "description": self.text, "inputSchema": self.arguments.model_json_schema(),
                "annotations": {"readOnlyHint": self.read_only, "destructiveHint": self.destructive}}


TOOLS: dict[str, Tool] = {}


def tool(arguments: type[BaseModel] = Arguments, read_only: bool = False, destructive: bool = False):
    def register(run):
        TOOLS[run.__name__] = Tool(run.__name__, " ".join(run.__doc__.split()), arguments, run, read_only, destructive)
        return run
    return register


# The screen

@tool(read_only=True)
async def get_status(_: Arguments) -> dict:
    """The mirror's version, uptime, CPU temperature, whether the screen is on, its brightness, privacy
    mode, the module instances running and the readings of the sensors connected."""
    from mirrordash_core.features.api.api import get_status as api_status
    from mirrordash_core.features.power.privacy import privacy_on
    return {**await api_status(), "privacy": privacy_on()}


@tool(Screen)
async def set_screen(arguments: Screen) -> dict:
    """Wake the screen (for the screen timeout, or for timeout_minutes), or turn it off."""
    from mirrordash_core.features.power.display_power import update_screen_state
    return await update_screen_state(arguments.model_dump(exclude_none=True))


@tool(Brightness)
async def set_brightness(arguments: Brightness) -> dict:
    """Set and save the screen's brightness, 10 to 100. Only screens that take it change (brightness_supported
    in get_status)."""
    from mirrordash_core.features.settings.system_settings import update_system_settings
    await update_system_settings(settings={"brightness": arguments.value})
    return {"brightness": arguments.value}


class Privacy(Arguments):
    on: bool


@tool(Privacy)
async def set_privacy(arguments: Privacy) -> dict:
    """Privacy mode on or off: on hides every module except the ones marked to show for guests."""
    from mirrordash_core.features.power.privacy import set_privacy as apply
    await apply(arguments.on)
    return {"privacy": arguments.on}


# The modules

def _schema_of(module: str) -> dict:
    from mirrordash_core.features.modules.module_files import find_entry_point
    from mirrordash_core.features.modules.schema import get_module_schema
    entry_point = find_entry_point(module)
    return (get_module_schema(entry_point) if entry_point else None) or {}


def _instance(config: dict, instance: str) -> dict:
    found = config.get("modules", {}).get(instance)
    if not isinstance(found, dict):
        raise ValueError(f"No module instance {instance!r}. list_modules gives the ones there are.")
    return found


@tool(read_only=True)
async def list_modules(_: Arguments) -> list[dict]:
    """Every module instance on the mirror: its id (instance), its module, whether it is turned on and
    running, its saved settings (secrets left out; a setting that isn't there has the schema's default)
    and what it exposes (control: true means control_module can set it)."""
    from mirrordash_core.features.backup.secret_settings import without_secrets
    from mirrordash_core.features.modules.client import module_host
    from mirrordash_core.features.mqtt.entities import declarations
    running = set(module_host.running)
    instances = []
    for instance, settings in without_secrets(load_config()).get("modules", {}).items():
        if not isinstance(settings, dict):
            continue
        module = str(settings.get("module", instance))
        instances.append({"instance": instance, "module": module, "enabled": settings.get("enabled", True),
                          "running": instance in running,
                          "settings": {key: value for key, value in settings.items() if key not in ("module", "enabled")},
                          "exposes": declarations(_schema_of(module))})
    return instances


class Module(Arguments):
    module: str = Field(description="A module's name, as list_modules gives it (mirrordash_weather)")


@tool(Module, read_only=True)
async def get_module_settings_schema(arguments: Module) -> dict:
    """The settings a module takes (its config_schema: types, defaults, choices, descriptions), and the
    settings every module takes (standard: where on the screen, heading, schedule ...). Read it before
    update_module_settings."""
    from mirrordash_core.forms import standard_schema_for
    schema = _schema_of(arguments.module)
    if not schema:
        raise ValueError(f"No installed module {arguments.module!r}, or it has no settings of its own.")
    return {"module": schema, "standard": standard_schema_for(schema)["properties"]}


class Enabled(Arguments):
    instance: str
    enabled: bool


@tool(Enabled)
async def set_module_enabled(arguments: Enabled) -> dict:
    """Turn a module instance on or off. Off keeps its settings; the other modules are reloaded."""
    from mirrordash_core.features.modules.instances import set_instances_enabled
    _instance(load_config(), arguments.instance)
    await set_instances_enabled({arguments.instance: arguments.enabled})
    return {"instance": arguments.instance, "enabled": arguments.enabled}


class Settings(Arguments):
    instance: str
    settings: dict = Field(description="Only the settings to change: {name: new value}. null takes a setting "
                                       "back to its default.")


@tool(Settings)
async def update_module_settings(arguments: Settings) -> dict:
    """Change some of a module instance's settings and reload the modules. The whole config is checked
    as when the admin page saves it; nothing is saved when a value is wrong."""
    config = load_config()
    saved = _instance(config, arguments.instance)
    schema = _schema_of(str(saved.get("module", arguments.instance)))
    _apply(saved, arguments.settings, schema)
    await _check_and_save(config, arguments.instance, schema)
    return {"instance": arguments.instance, "changed": sorted(arguments.settings)}


def _apply(saved: dict, settings: dict, schema: dict) -> None:
    """settings into an instance's saved ones: only the module's and the standard ones; null takes one away."""
    known = {*schema.get("properties", {}), *STANDARD_FIELDS}
    if schema and (unknown := sorted(set(settings) - known)):
        raise ValueError(f"Not settings of this module: {', '.join(unknown)}. get_module_settings_schema lists them.")
    if fixed := {"module", "enabled"} & set(settings):
        raise ValueError(f"{', '.join(sorted(fixed))} isn't a setting: set_module_enabled turns an instance on or off.")
    for key, value in settings.items():
        if value is None:
            saved.pop(key, None)
        else:
            saved[key] = value


async def _check_and_save(config: dict, instance: str, schema: dict) -> None:
    """The whole config checked as when the admin page saves an instance, then saved and the modules reloaded;
    nothing is saved when a value is wrong."""
    from mirrordash_core.features.modules import guard
    from mirrordash_core.features.modules.client import module_host
    from mirrordash_core.features.modules.schema import validate_config
    from mirrordash_core.features.modules.setting_rules import broken_rules
    from mirrordash_core.features.modules.shared_settings import (
        missing_required_shared,
        with_shared,
    )
    validate_config(config)  # ValueError with what is wrong
    as_the_module_gets_them = with_shared(config["modules"][instance], config, schema)
    if broken := {**missing_required_shared(as_the_module_gets_them, schema), **broken_rules(as_the_module_gets_them, schema)}:
        raise ValueError("; ".join(f"{name}: {why}" for name, why in broken.items()))
    save_config(config)
    guard.note("changed", instance)  # as a save in the admin page: the crash guard pauses the module changed last
    guard.release(instance)
    await module_host.reload_modules()


class NewInstance(Arguments):
    module: str = Field(description="An installed module's name (list_installed_modules)")
    settings: dict = Field(default_factory=dict, description="Its settings: {name: value}; the rest take the "
                                                             "schema's defaults (get_module_settings_schema)")


@tool(NewInstance)
async def add_module_instance(arguments: NewInstance) -> dict:
    """Put a module on the screen: a new instance of an installed module, with the settings given, turned on.
    The first instance is named after the module, the next ones name-2, name-3 ... A module may need some
    settings before it shows anything (get_module_settings_schema: required)."""
    from mirrordash_core.features.modules.module_files import find_entry_point
    from mirrordash_core.features.modules.routes import _new_instance_id
    if not find_entry_point(arguments.module):
        raise ValueError(f"No installed module {arguments.module!r}. list_installed_modules gives the ones there are; "
                         "install_module installs one.")
    config = load_config()
    instance = _new_instance_id(arguments.module, config.setdefault("modules", {}))
    saved = {"module": arguments.module, "enabled": True}
    _apply(saved, arguments.settings, _schema_of(arguments.module))
    config["modules"][instance] = saved
    await _check_and_save(config, instance, _schema_of(arguments.module))
    return {"instance": instance, "module": arguments.module}


class Instance(Arguments):
    instance: str


@tool(Instance)
async def remove_module_instance(arguments: Instance) -> dict:
    """Take a module instance off the mirror, with its settings. The module stays installed (uninstall_module
    removes it)."""
    from mirrordash_core.features.modules.client import module_host
    config = load_config()
    _instance(config, arguments.instance)
    del config["modules"][arguments.instance]
    config.get("mqtt", {}).get("modules", {}).pop(arguments.instance, None)  # a new instance of that name starts unshared
    save_config(config)
    await module_host.reload_modules()
    return {"removed": arguments.instance}


class Control(Arguments):
    instance: str
    name: str = Field(description="What the instance exposes with control: true (list_modules)")
    value: bool | float | str | None = Field(None, description="true/false for a switch, a number, a text, one of "
                                                               "a select's options; nothing for a button")


@tool(Control)
async def control_module(arguments: Control) -> dict:
    """Set something a running module instance exposes for control: a switch, a number, a text, a select,
    or press its button. What it does is the module's own (its README says)."""
    from mirrordash_core.features.modules.client import module_host
    from mirrordash_core.features.mqtt.entities import command_value, declarations
    saved = _instance(load_config(), arguments.instance)
    entity = declarations(_schema_of(str(saved.get("module", arguments.instance)))).get(arguments.name)
    if not entity or not entity["control"]:
        raise ValueError(f"{arguments.instance} exposes no {arguments.name!r} to control.")
    value = arguments.value
    # command_value checks a value as Home Assistant sends it, so that is how it gets ours
    payload = "PRESS" if value is None else ("ON" if value else "OFF") if isinstance(value, bool) else str(value)
    if not await module_host.control(arguments.instance, arguments.name, command_value(entity, payload)):
        raise ValueError("The module isn't running.")
    return {"instance": arguments.instance, "name": arguments.name, "value": value}


# Looking for what went wrong

class Logs(Arguments):
    kind: Literal["system", "modules", "raspberry"] = Field("system", description="system: the app's own log; modules: "
                                                            "the modules'; raspberry: the whole system's journal")
    lines: int = Field(100, ge=1, le=1000)
    module: str | None = Field(None, description="With modules: only this module's lines")


@tool(Logs, read_only=True)
async def get_logs(arguments: Logs) -> str:
    """The last lines of one of the mirror's logs."""
    from mirrordash_core.features.logs.routes import get_logs as read_logs
    return (await read_logs(arguments.kind, arguments.lines, arguments.module))["logs"]


# Installing, updating and removing modules: one at a time, as the admin page's jobs (admin.start_job). Each ends
# with the app restarting, so the assistant's next call may find the mirror away for a few seconds.

async def _as_a_job(make: Callable[[], Awaitable[object]]) -> object:
    """make() as the admin page's one package job, waited for: its error is the tool's."""
    from mirrordash_core import admin
    result = {}

    async def work():
        result["value"] = await make()
    if admin.start_job(work) is None:
        raise ValueError("Another install or update is running. Try again in a few minutes.")
    await asyncio.shield(admin._job_task)
    if (status := admin.job_status())["state"] == "failed":
        raise ValueError(status["error"] or "It failed.")
    return result["value"]


@tool(read_only=True)
async def list_installed_modules(_: Arguments) -> list[dict]:
    """The modules installed on the mirror: name (for add_module_instance), package (for update_modules and
    uninstall_module), version, the GitHub repository it came from, and its instances."""
    from mirrordash_core.features.modules.service import list_modules as installed
    return [{"name": name, "package": module["package_name"], "version": module["version"], "repo": module["repo"],
             "title": module["schema"].get("title"), "instances": [instance["id"] for instance in module["instances"]]}
            for name, module in (await installed())["modules"].items()]


@tool(read_only=True)
async def check_module_updates(_: Arguments) -> list[dict]:
    """The installed modules that have a newer release (from GitHub or PyPI), and the version. One with
    needs can't be updated before MirrorDash is."""
    from mirrordash_core.features.modules.service import module_updates
    return [{"package": update["package_name"], "installed": update.get("current_version"),
             "latest": update["latest_version"], "target": update["target"], "needs": update.get("needs")}
            for update in (await module_updates())[0]]


class Package(Arguments):
    package: str = Field(description="A module from PyPI (mirrordash-weather) or GitHub "
                                     "(git+https://github.com/owner/mirrordash-name, its latest release is taken)")


@tool(Package)
async def install_module(arguments: Package) -> dict:
    """Install a module, then the app restarts (a few seconds). Only modules from sources you trust: a
    module runs code on the mirror, though in its own sandbox. add_module_instance then puts it on the screen."""
    from mirrordash_core.features.modules.service import install_module as install
    from mirrordash_core.features.modules.service import noted
    return await _as_a_job(lambda: noted(install(arguments.package), arguments.package))


class Packages(Arguments):
    packages: list[str] | None = Field(None, description="Their targets from check_module_updates; nothing: "
                                                         "every module with an update it can take")


@tool(Packages)
async def update_modules(arguments: Packages) -> dict:
    """Update modules to their latest release in one go, then the app restarts. One that doesn't install or
    load stays as it was."""
    from mirrordash_core.features.modules.service import module_updates, noted
    from mirrordash_core.features.modules.service import update_modules as update
    targets = arguments.packages or [found["target"] for found in (await module_updates())[0] if not found.get("needs")]
    if not targets:
        return {"updated": [], "message": "Every module is up to date."}
    return await _as_a_job(lambda: noted(update(*targets), *targets))


class InstalledPackage(Arguments):
    package: str = Field(description="Its package, as list_installed_modules gives it")


@tool(InstalledPackage)
async def uninstall_module(arguments: InstalledPackage) -> dict:
    """Uninstall a module and delete every instance of it with their settings, then the app restarts."""
    from mirrordash_core.features.modules.service import uninstall_module as uninstall
    return await _as_a_job(lambda: uninstall(arguments.package))


# The settings every module inherits

@tool(read_only=True)
async def get_global_settings(_: Arguments) -> dict:
    """The settings every module inherits (language, time zone, the place for weather and the sun, units,
    the cards' size ...): what is saved, and the schema of each (type, choices, default)."""
    from mirrordash_core.features.settings.globals_schema import get_globals_schema
    schema = (await get_globals_schema())["properties"]
    return {"settings": load_config().get("globals", {}), "schema": schema}


class GlobalSettings(Arguments):
    settings: dict = Field(description="Only the ones to change: {name: new value}; null takes one back to its default")


@tool(GlobalSettings)
async def update_global_settings(arguments: GlobalSettings) -> dict:
    """Change some of the settings every module inherits, checked as the admin page's Settings tab checks
    them; the screen and the modules take them at once (a new time zone is set on the system too)."""
    from mirrordash_core.features.modules.client import module_host
    from mirrordash_core.features.modules.schema import (
        _check_module_settings,
        validate_config,
    )
    from mirrordash_core.features.power.privacy import screen_message
    from mirrordash_core.features.settings.globals_schema import get_globals_schema
    from mirrordash_core.forms import cast_values_by_schema
    from mirrordash_core.host import apply_system_timezone, run_in_background
    from mirrordash_core.screen import manager
    schema = await get_globals_schema()
    if unknown := sorted(set(arguments.settings) - set(schema["properties"])):
        raise ValueError(f"Not global settings: {', '.join(unknown)}. get_global_settings lists them.")
    config = load_config()
    old_timezone = config.get("globals", {}).get("timezone")
    merged = dict(config.get("globals", {}))
    for key, value in arguments.settings.items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    config["globals"] = cast_values_by_schema(merged, schema)
    # The admin page's form offers only its choices; an assistant may send anything, so the values are checked
    # against the schema as a module's are
    _check_module_settings("Global settings", {key: config["globals"][key] for key in arguments.settings
                                               if key in config["globals"]}, schema["properties"])
    validate_config(config)  # ValueError with what is wrong
    save_config(config)
    if (timezone := config["globals"].get("timezone")) and timezone != old_timezone:
        run_in_background(apply_system_timezone(timezone))
    await manager.broadcast(screen_message(config))
    await module_host.reload_modules()
    return {"changed": sorted(arguments.settings)}


# Updates of MirrorDash itself and of the OS (the modules': check_module_updates, update_modules)

@tool(read_only=True)
async def check_updates(_: Arguments) -> dict:
    """Ask GitHub now whether there is a newer MirrorDash (this fork's releases) or a newer OS for the mirror.
    app: current_version, latest_version, update_available, needs_python (a newer Python the update brings),
    blocked (modules that don't work with that Python). os: installed_build, newest_build, update_available,
    failed_build (an OS update that failed and is skipped), or supported false (no A/B OS updates)."""
    from mirrordash_core.features.updates.service import (
        check_core_update,
        check_os_update,
        incompatible,
    )
    answer = {}
    try:
        app = await check_core_update()
        blocked = incompatible.get("modules") if incompatible.get("version") == app.get("latest_version") else None
        answer["app"] = {**app, "blocked": blocked or None}
    except Exception as e:
        answer["app"] = {"error": str(getattr(e, "detail", None) or e)}
    try:
        os_update = await check_os_update()
        if os_update.get("supported"):
            bundle = os_update.get("bundle") or {}
            os_update = {"supported": True, "installed_build": os_update["installed_build"],
                         "newest_build": bundle.get("build"), "newest_tag": bundle.get("tag"),
                         "update_available": os_update["update_available"], "failed_build": os_update.get("failed_build")}
        answer["os"] = os_update
    except Exception as e:
        answer["os"] = {"error": str(getattr(e, "detail", None) or e)}
    return answer


class AppUpdate(Arguments):
    turn_off: list[str] = Field([], description="Only when check_updates says the update is blocked: the "
                                                "modules (as blocked lists them) to turn off so it can go ahead")


@tool(AppUpdate)
async def update_app(arguments: AppUpdate) -> dict:
    """Install the newest MirrorDash from check_updates, then the app restarts into it (a minute or a few:
    reconnect and call get_status). The old version stays, and comes back by itself if the new one doesn't start."""
    from mirrordash_core.features.updates.service import check_core_update, update_core
    if not (await check_core_update())["update_available"]:
        raise ValueError("MirrorDash is already the newest version.")
    return await _as_a_job(lambda: update_core(tuple(arguments.turn_off)))


@tool()
async def update_os(_: Arguments) -> dict:
    """Start installing the newest OS from check_updates: downloads, installs, and restarts the mirror,
    10-30 minutes; it doesn't wait. If the new OS doesn't work, the mirror goes back to the old one by itself.
    Ask the owner first: the mirror is away while it runs."""
    from mirrordash_core import admin
    from mirrordash_core.features.updates.service import check_os_update
    from mirrordash_core.features.updates.service import update_os as install
    data = await check_os_update()
    if not data.get("supported"):
        raise ValueError("This mirror's OS isn't updated this way.")
    if not data.get("update_available"):
        raise ValueError("There is no newer OS to install.")
    bundle = data["bundle"]
    if admin.start_job(lambda: install(bundle)) is None:
        raise ValueError("Another install or update is running. Try again in a few minutes.")
    return {"started": True, "build": bundle["build"], "tag": bundle["tag"],
            "note": "The mirror restarts when it's installed; call get_status in about 30 minutes."}


# The screen as people see it

class Screenshot(Arguments):
    full_size: bool = Field(False, description="Every pixel; by default every second one (a quarter of the size), "
                                               "enough to see the layout")


@tool(Screenshot, read_only=True)
async def get_screenshot(arguments: Screenshot):
    """A picture (PNG) of what the mirror's screen shows right now, the way people see it: to check the layout
    after a change. Privacy mode and a screen that is off show as they are."""
    from mirrordash_core.features.mcp.protocol import Image
    from mirrordash_core.features.mcp.screenshot import ScreenshotError, screenshot
    try:
        return Image(await asyncio.to_thread(screenshot, 1 if arguments.full_size else 2))
    except ScreenshotError as e:
        raise ValueError(str(e)) from e


# Restarting

@tool()
async def restart_app(_: Arguments) -> dict:
    """Restart the MirrorDash app (a few seconds; the screen reloads). Not the computer: reboot_mirror."""
    from mirrordash_core.host import run_in_background, run_restart
    run_in_background(run_restart())
    return {"restarting": "app"}


@tool()
async def reboot_mirror(_: Arguments) -> dict:
    """Restart the whole mirror, the computer too (about a minute away)."""
    from mirrordash_core.host import reboot_system, sudo_allowed
    if not await sudo_allowed("/usr/sbin/reboot"):
        raise ValueError("Restarting the mirror isn't allowed on this OS image.")
    await reboot_system(delay_sec=2.0)
    return {"restarting": "mirror"}
