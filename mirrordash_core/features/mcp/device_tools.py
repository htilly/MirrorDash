# SPDX-License-Identifier: AGPL-3.0-only
"""MCP tools for the Hardware tab's sensors and inputs on the GPIO header."""

from typing import Literal

from pydantic import Field

from mirrordash_core.config import load_config
from mirrordash_core.features.hardware.devices import BUTTON_TYPES, DEVICE_TYPES
from mirrordash_core.features.mcp.tools import Arguments, tool


@tool(read_only=True)
async def get_devices(_: Arguments) -> dict:
    """The sensors and inputs connected and what they read now, and what can be added: the device types, the
    free pins, a button's actions and long press lengths."""
    from mirrordash_core.features.hardware import devices, routes
    system = load_config().get("system", {})
    status = (await routes.get_gpio_status()).body.decode()
    return {"devices": devices.get_devices(system), "types": DEVICE_TYPES, "gpio_pins": devices.GPIO_HEADER_PINS,
            "button_actions": devices.BUTTON_ACTIONS, "long_press_choices": devices.LONG_PRESS_CHOICES,
            "status_html": status}


class NewDevice(Arguments):
    type: str = Field(description="One of the types get_devices lists")
    pin: int | None = Field(None, description="The GPIO (BCM) pin, for a type with a pin")
    address: str = Field("", description="The I2C address, for a type with one")
    temperature: int | None = Field(None, description="The temperature a fan starts at, for a fan type")


async def _saved(config: dict, devices: list[dict]) -> dict:
    from mirrordash_core.features.hardware.routes import save_devices
    restart_needed, error = await save_devices(config, devices)
    if error:
        raise ValueError(error)
    return {"devices": devices, "restart_needed": restart_needed}


@tool(NewDevice)
async def add_device(arguments: NewDevice) -> dict:
    """Add a sensor or input wired to the mirror. reboot_mirror starts it when restart_needed."""
    from mirrordash_core.features.hardware.routes import new_device
    if arguments.type not in DEVICE_TYPES:
        raise ValueError(f"Not a device type. There are: {', '.join(DEVICE_TYPES)}.")
    config = load_config()
    devices = list(config.get("system", {}).get("devices", []))
    if any(device.get("type") == arguments.type for device in devices):
        raise ValueError("That is connected already.")
    device = new_device(arguments.type, str(arguments.pin), arguments.address, str(arguments.temperature))
    return await _saved(config, [*devices, device])


class DeviceType(Arguments):
    type: str


@tool(DeviceType, destructive=True)
async def remove_device(arguments: DeviceType) -> dict:
    """Remove a sensor or input."""
    config = load_config()
    devices = config.get("system", {}).get("devices", [])
    rest = [device for device in devices if device.get("type") != arguments.type]
    if len(rest) == len(devices):
        raise ValueError("No such device is connected.")
    return await _saved(config, rest)


class Button(Arguments):
    type: Literal[BUTTON_TYPES] = "button"
    single: str = "none"
    double: str = "none"
    triple: str = "none"
    long: str = "none"
    long_press: float | None = Field(None, description="How long a long press is, in seconds")


@tool(Button)
async def set_button_actions(arguments: Button) -> dict:
    """What a push button's presses do (get_devices: button_actions). A press left out does nothing."""
    from mirrordash_core.features.hardware.devices import DEFAULT_LONG_PRESS
    from mirrordash_core.features.hardware.routes import set_button_actions as save
    actions = {press: getattr(arguments, press) for press in ("single", "double", "triple", "long")}
    if error := save(arguments.type, actions, arguments.long_press or DEFAULT_LONG_PRESS):
        raise ValueError(error)
    return {"button": arguments.type, "actions": actions}
