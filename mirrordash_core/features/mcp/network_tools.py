# SPDX-License-Identifier: AGPL-3.0-only
"""MCP tools for the Wi-Fi and the admin password."""

from pydantic import Field

from mirrordash_core.features.mcp.tools import Arguments, tool


@tool(read_only=True)
async def get_wifi(_: Arguments) -> dict:
    """The network the mirror is on, the Wi-Fi networks in reach and a change of network that failed."""
    from mirrordash_core.features.wifi import network
    return {"connection": await network.get_wifi_info(), "networks": await network.scan_wifi_networks(),
            "failed_switch": network.failed_switch}


class Wifi(Arguments):
    ssid: str = Field(min_length=1)
    password: str | None = None


@tool(Wifi, destructive=True)
async def connect_wifi(arguments: Wifi) -> dict:
    """Move the mirror to another Wi-Fi, a second after this answer; you lose it until you are on that network
    too. If it can't join, it goes back. Ask the owner first."""
    from mirrordash_core.features.wifi.routes import start_switch
    start_switch(arguments.ssid.strip(), arguments.password or None)
    return {"switching_to": arguments.ssid}


class Password(Arguments):
    current_password: str
    new_password: str


@tool(Password, destructive=True)
async def change_admin_password(arguments: Password) -> dict:
    """Change the admin page's password (the owner gives both); every browser is logged out."""
    from mirrordash_core.features.auth.routes import set_password
    await set_password(arguments.current_password, arguments.new_password, "mcp")
    return {"changed": True}
