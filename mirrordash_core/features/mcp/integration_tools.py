# SPDX-License-Identifier: AGPL-3.0-only
"""MCP tools for what connects to the mirror: MQTT (Home Assistant), Matter, the GitHub token, the API's token
and MCP's own."""

from typing import Literal

from pydantic import Field

from mirrordash_core.config import load_config
from mirrordash_core.features.mcp.tools import Arguments, tool


@tool(read_only=True)
async def get_integrations(_: Arguments) -> dict:
    """How MQTT, Matter (with the pairing code), the GitHub token, the API token and MCP are set up. Passwords
    and tokens are never given."""
    from mirrordash_core.features.matter import node
    from mirrordash_core.features.mqtt.bridge import mqtt_bridge
    from mirrordash_core.features.mqtt.routes import _shareable
    config = load_config()
    mqtt = {key: value for key, value in config.get("mqtt", {}).items() if key != "password"}
    enabled, pairing = node.pairing()
    return {"mqtt": {**mqtt, "status": mqtt_bridge.status, "has_password": bool(config.get("mqtt", {}).get("password")),
                     "shareable": _shareable(config)},
            "matter": {"enabled": enabled, "pairing": pairing},
            "github_token": config.get("github", {}).get("saved") or None,
            "api_token": config.get("api_token", {}).get("created") or None,
            "mcp_token": config.get("mcp", {}).get("created") or None}


class Share(Arguments):
    share: bool = Field(False, description="Home Assistant sees what the instance exposes")
    control: list[str] = Field(default_factory=list, description="The exposed names it may also set")


class Mqtt(Arguments):
    host: str = Field(description="The broker: a host name or an IP address")
    port: int | None = Field(None, ge=1, le=65535)
    username: str = ""
    password: str = Field("", description="Empty keeps the saved one")
    tls: bool = False
    control_screen: bool = Field(False, description="Home Assistant may run the screen")
    control_modules: bool = Field(False, description="Home Assistant may turn modules on and off")
    modules: dict[str, Share] | None = Field(None, description="Per instance id; nothing keeps the saved choices")


@tool(Mqtt, destructive=True)
async def set_mqtt(arguments: Mqtt) -> dict:
    """Turn MQTT on with these settings (the whole card: get_integrations gives what is saved, so send what
    should stay). Ask before giving Home Assistant control."""
    from mirrordash_core.features.mqtt.routes import save_broker
    modules = arguments.modules
    if modules is None:
        modules = {name: Share(**choice) for name, choice in (load_config().get("mqtt", {}).get("modules") or {}).items()}
    flag = {True: "on", False: ""}
    await save_broker({
        "host": arguments.host, "port": arguments.port, "username": arguments.username, "password": arguments.password,
        "tls": flag[arguments.tls], "control_screen": flag[arguments.control_screen],
        "control_modules": flag[arguments.control_modules],
        "share": {name: flag[choice.share] for name, choice in modules.items()},
        "control": {name: choice.control for name, choice in modules.items()}})
    return {"mqtt": "on"}


@tool(destructive=True)
async def turn_mqtt_off(_: Arguments) -> dict:
    """Turn MQTT off; the mirror leaves Home Assistant."""
    from mirrordash_core.features.mqtt.routes import turn_off
    return {"mqtt": "off", "removed_from_home_assistant": await turn_off()}


class Matter(Arguments):
    action: Literal["on", "off", "reset_pairing"] = Field(description="reset_pairing forgets every home the mirror "
                                                                      "is paired with")


@tool(Matter, destructive=True)
async def set_matter(arguments: Matter) -> dict:
    """Matter (the screen as a light in Apple Home, Google Home ...) on or off, or paired anew."""
    from mirrordash_core.features.matter import node
    if arguments.action == "off":
        await node.stop_matter()
        return {"matter": "off"}
    if arguments.action == "on":
        (node.MATTER_DIR / "pairing.json").unlink(missing_ok=True)  # the node writes it anew once it is up
    else:
        await node.forget_homes()
    if not await node.start_matter():
        raise ValueError("Matter didn't start. get_logs has the details.")
    return {"matter": "on", "note": "get_integrations gives the pairing code once it is up."}


class GithubToken(Arguments):
    token: str | None = Field(None, description="The token; null removes the saved one")


@tool(GithubToken, destructive=True)
async def set_github_token(arguments: GithubToken) -> dict:
    """Save (once GitHub takes it) or remove the token the mirror asks GitHub with."""
    # As the Developer card does it (features/github/routes.py): checked with GitHub before it is saved
    import datetime

    from mirrordash_core.config import load_config, save_config
    from mirrordash_core.features.github.routes import check
    config = load_config()
    if arguments.token is None:
        config.pop("github", None)
        save_config(config)
        return {"github_token": None}
    token = arguments.token.strip()
    if not token.isascii() or not token.isprintable() or " " in token or not 0 < len(token) <= 255:  # it goes in a header
        raise ValueError("That isn't a GitHub token.")
    limit, problem = await check(token)
    if limit is None:
        raise ValueError(problem)
    config["github"] = {"token": token, "saved": datetime.date.today().isoformat()}
    save_config(config)
    return {"requests_an_hour": limit["limit"]}


class Token(Arguments):
    action: Literal["create", "remove"]


@tool(Token, destructive=True)
async def set_api_token(arguments: Token) -> dict:
    """A new token for the API (/api/v1), shown only in this answer and replacing the old one, or remove it."""
    from mirrordash_core.features.api.routes import forget_api_token, issue_api_token
    if arguments.action == "remove":
        forget_api_token()
        return {"api_token": None}
    return {"api_token": issue_api_token()}


@tool(Token, destructive=True)
async def set_mcp_token(arguments: Token) -> dict:
    """A new MCP token, or turn MCP off. Either way the token you are using stops working at once: with create,
    give the owner the new one; after remove, only the admin page turns MCP on again."""
    from mirrordash_core.features.mcp.routes import forget_mcp_token, issue_mcp_token
    if arguments.action == "remove":
        forget_mcp_token()
        return {"mcp": "off"}
    return {"mcp_token": issue_mcp_token()}
