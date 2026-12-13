# SPDX-License-Identifier: AGPL-3.0-only
"""What an assistant can do with the mirror over MCP. Each tool is a function: its name is the tool's, its
docstring what the assistant reads, its one parameter a pydantic model that is both the input schema and
the check at the trust boundary. They call the same functions as the admin page, the API and MQTT.

Not here yet: adding, removing, installing and updating modules, the global settings, restarts."""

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

    def description(self) -> dict:
        return {"name": self.name, "description": self.text, "inputSchema": self.arguments.model_json_schema(),
                "annotations": {"readOnlyHint": self.read_only}}


TOOLS: dict[str, Tool] = {}


def tool(arguments: type[BaseModel] = Arguments, read_only: bool = False):
    def register(run):
        TOOLS[run.__name__] = Tool(run.__name__, " ".join(run.__doc__.split()), arguments, run, read_only)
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
    from mirrordash_core.features.modules import guard
    from mirrordash_core.features.modules.client import module_host
    from mirrordash_core.features.modules.schema import validate_config
    from mirrordash_core.features.modules.setting_rules import broken_rules
    from mirrordash_core.features.modules.shared_settings import (
        missing_required_shared,
        with_shared,
    )
    config = load_config()
    saved = _instance(config, arguments.instance)
    schema = _schema_of(str(saved.get("module", arguments.instance)))
    known = {*schema.get("properties", {}), *STANDARD_FIELDS}
    if schema and (unknown := sorted(set(arguments.settings) - known)):
        raise ValueError(f"Not settings of this module: {', '.join(unknown)}. get_module_settings_schema lists them.")
    if fixed := {"module", "enabled"} & set(arguments.settings):
        raise ValueError(f"{', '.join(sorted(fixed))} isn't a setting: set_module_enabled turns an instance on or off.")
    for key, value in arguments.settings.items():
        if value is None:
            saved.pop(key, None)
        else:
            saved[key] = value
    validate_config(config)  # ValueError with what is wrong
    as_the_module_gets_them = with_shared(saved, config, schema)
    if broken := {**missing_required_shared(as_the_module_gets_them, schema), **broken_rules(as_the_module_gets_them, schema)}:
        raise ValueError("; ".join(f"{name}: {why}" for name, why in broken.items()))
    save_config(config)
    guard.note("changed", arguments.instance)  # as a save in the admin page: the crash guard pauses the module changed last
    guard.release(arguments.instance)
    await module_host.reload_modules()
    return {"instance": arguments.instance, "changed": sorted(arguments.settings)}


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
