"""POST /mcp for an AI assistant: only the MCP token opens it, and its tools run the mirror as the admin page does."""
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from mirrordash_core.admin import hash_password, require_api_key, token_hash
from mirrordash_core.app import app
from mirrordash_core.features.mcp import tools

TOKEN = "t0ken-for-the-assistant"
API_TOKEN = "t0ken-for-home-assistant"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SCHEMA = {"properties": {"city": {"type": "string", "maxLength": 10}, "api_key": {"type": "string", "format": "password"}},
          "exposes": {"message": {"type": "text", "control": True}, "temperature": {"type": "sensor"}}}


def config():
    return {"admin_auth": {"hash": hash_password("secret", "salt"), "salt": "salt"},
            "api_token": {"hash": token_hash(API_TOKEN)}, "mcp": {"hash": token_hash(TOKEN), "created": "2026-12-13"},
            "system": {"brightness": 70},
            "modules": {"weather-1": {"module": "mirrordash_weather", "enabled": True, "city": "Lund", "api_key": "s3cret"}}}


@pytest.fixture
def client():
    with patch("mirrordash_core.features.mcp.routes.load_config", side_effect=config), \
         patch("mirrordash_core.features.mcp.tools.load_config", side_effect=config), \
         patch.object(tools, "_schema_of", return_value=SCHEMA):
        yield TestClient(app)


def rpc(client, method, params=None, **more):
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, headers=AUTH, **more)


def call(client, name, arguments=None):
    """A tool's result: (what it returned, whether it failed)."""
    result = rpc(client, "tools/call", {"name": name, "arguments": arguments or {}}).json()["result"]
    text = result["content"][0]["text"]
    return (text if result.get("isError") else json.loads(text)), result.get("isError", False)


def test_only_the_mcp_token_opens_it(client):
    message = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    assert client.post("/mcp", json=message).status_code == 401
    for wrong in (API_TOKEN, "secret", "", "wrong"):  # the API's token and the admin password aren't it
        assert client.post("/mcp", json=message, headers={"Authorization": f"Bearer {wrong}"}).status_code == 401
    assert client.post("/mcp", json=message, headers={"X-API-Key": "secret"}).status_code == 401
    assert client.post("/mcp", json=message, headers=AUTH).json() == {"jsonrpc": "2.0", "id": 1, "result": {}}
    # A web page on another site, even one that got hold of the token
    assert client.post("/mcp", json=message, headers={**AUTH, "Origin": "http://evil.example"}).status_code == 403


def test_off_until_a_token_is_made():
    with patch("mirrordash_core.features.mcp.routes.load_config", return_value={"system": {}}):
        assert TestClient(app).post("/mcp", json={}, headers={"Authorization": "Bearer "}).status_code == 401


def test_it_speaks_the_protocol(client):
    start = rpc(client, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}).json()["result"]
    assert start["protocolVersion"] == "2025-06-18" and start["capabilities"] == {"tools": {}}
    assert rpc(client, "initialize", {"protocolVersion": "1999-01-01"}).json()["result"]["protocolVersion"] == "2025-11-25"
    # A notification gets no answer
    r = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=AUTH)
    assert r.status_code == 202 and not r.content
    listed = {tool["name"]: tool for tool in rpc(client, "tools/list").json()["result"]["tools"]}
    assert listed.keys() == tools.TOOLS.keys() and "get_status" in listed
    assert listed["set_brightness"]["inputSchema"]["properties"]["value"]["maximum"] == 100
    assert listed["get_status"]["annotations"]["readOnlyHint"] and not listed["set_screen"]["annotations"]["readOnlyHint"]
    assert rpc(client, "resources/list").json()["error"]["code"] == -32601
    assert rpc(client, "tools/call", {"name": "format_the_card"}).json()["error"]["code"] == -32602
    assert client.post("/mcp", content=b"{not json", headers=AUTH).json()["error"]["code"] == -32700
    assert client.post("/mcp", json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}], headers=AUTH).json()["error"]["code"] == -32600
    assert client.get("/mcp", headers=AUTH).status_code == 405


def test_the_screen_tools(client):
    from mirrordash_core.features.power.display_power import display_power_manager
    with patch.object(display_power_manager, "wake") as wake:
        assert call(client, "set_screen", {"state": "on", "timeout_minutes": 2}) == ({"status": "success", "message": "Screen turned on"}, False)
    wake.assert_called_once_with(2)
    with patch("mirrordash_core.features.settings.system_settings.update_system_settings", new_callable=AsyncMock) as save:
        assert call(client, "set_brightness", {"value": 40}) == ({"brightness": 40}, False)
        text, failed = call(client, "set_brightness", {"value": 5})  # said to the assistant, which tries again
        assert failed and "value" in text
    save.assert_awaited_once_with(settings={"brightness": 40})
    with patch("mirrordash_core.features.power.privacy.set_privacy", new_callable=AsyncMock) as privacy:
        assert call(client, "set_privacy", {"on": True, "on_purpose": 1})[1]  # an argument that isn't one
        call(client, "set_privacy", {"on": True})
    privacy.assert_awaited_once_with(True)


def test_modules_are_listed_without_their_secrets(client):
    with patch("mirrordash_core.features.backup.secret_settings.module_secrets", return_value={"api_key": True}):
        (module,), failed = call(client, "list_modules")
    assert not failed and module["instance"] == "weather-1" and module["settings"] == {"city": "Lund"}
    assert "s3cret" not in json.dumps(module)
    assert module["exposes"]["message"]["control"] and not module["exposes"]["temperature"]["control"]


def test_settings_are_checked_before_they_are_saved(client):
    from mirrordash_core.features.modules.client import module_host
    with patch("mirrordash_core.features.mcp.tools.save_config") as save, \
         patch("mirrordash_core.features.modules.schema.validate_config"), \
         patch.object(module_host, "reload_modules", new_callable=AsyncMock) as reload:
        assert call(client, "update_module_settings", {"instance": "weather-1", "settings": {"town": "Malmö"}})[1]  # no such setting
        assert call(client, "update_module_settings", {"instance": "weather-1", "settings": {"enabled": False}})[1]
        assert call(client, "update_module_settings", {"instance": "weather-1", "settings": {"city": "Kristianstad"}})[1]  # maxLength
        assert call(client, "update_module_settings", {"instance": "clock-9", "settings": {"city": "Malmö"}})[1]
        save.assert_not_called()
        assert not call(client, "update_module_settings", {"instance": "weather-1", "settings": {"city": "Malmö", "api_key": None}})[1]
    saved = save.call_args.args[0]["modules"]["weather-1"]
    assert saved == {"module": "mirrordash_weather", "enabled": True, "city": "Malmö"}  # null took the key back to its default
    reload.assert_awaited_once()


def test_a_module_is_controlled_only_through_what_it_exposes_for_it(client):
    from mirrordash_core.features.modules.client import module_host
    with patch.object(module_host, "control", new_callable=AsyncMock, return_value=True) as control:
        assert call(client, "control_module", {"instance": "weather-1", "name": "temperature", "value": "9"})[1]  # a sensor
        assert call(client, "control_module", {"instance": "weather-1", "name": "message", "value": "line\nbreak"})[1]
        control.assert_not_awaited()
        assert not call(client, "control_module", {"instance": "weather-1", "name": "message", "value": "Hej"})[1]
    control.assert_awaited_once_with("weather-1", "message", "Hej")


def test_an_instance_is_added_checked_and_removed(client):
    from mirrordash_core.features.modules.client import module_host
    with patch("mirrordash_core.features.mcp.tools.save_config") as save, \
         patch("mirrordash_core.features.modules.schema.validate_config"), \
         patch("mirrordash_core.features.modules.module_files.find_entry_point", side_effect=lambda name: name == "mirrordash_weather"), \
         patch.object(module_host, "reload_modules", new_callable=AsyncMock) as reload:
        assert call(client, "add_module_instance", {"module": "mirrordash_bingo"})[1]  # not installed
        assert call(client, "add_module_instance", {"module": "mirrordash_weather", "settings": {"city": "Kristianstad"}})[1]
        assert call(client, "add_module_instance", {"module": "mirrordash_weather", "settings": {"enabled": False}})[1]
        save.assert_not_called()
        added, failed = call(client, "add_module_instance", {"module": "mirrordash_weather", "settings": {"city": "Ystad"}})
        # weather-1 is already an instance of the module: the new one is its second
        assert not failed and added == {"instance": "mirrordash_weather-2", "module": "mirrordash_weather"}
        assert save.call_args.args[0]["modules"]["mirrordash_weather-2"] == {"module": "mirrordash_weather", "enabled": True, "city": "Ystad"}
        assert save.call_args.args[0]["modules"]["weather-1"]["city"] == "Lund"  # the one there was is left as it was
        assert call(client, "remove_module_instance", {"instance": "clock-9"})[1]
        assert call(client, "remove_module_instance", {"instance": "weather-1"}) == ({"removed": "weather-1"}, False)
        assert "weather-1" not in save.call_args.args[0]["modules"]
    assert reload.await_count == 2


def test_package_changes_run_as_the_admin_pages_one_job(client):
    from mirrordash_core import admin
    with patch("mirrordash_core.features.modules.service.install_module", new_callable=AsyncMock,
               return_value={"status": "success", "message": "Installed. Restarting..."}) as install, \
         patch("mirrordash_core.features.modules.service.guard.note"):
        assert call(client, "install_module", {"package": "mirrordash-bingo"}) == (
            {"status": "success", "message": "Installed. Restarting..."}, False)
    install.assert_awaited_once_with("mirrordash-bingo")
    with patch("mirrordash_core.features.modules.service.uninstall_module", new_callable=AsyncMock,
               side_effect=ValueError("Uninstall failed: no such package")):
        assert call(client, "uninstall_module", {"package": "mirrordash-bingo"}) == ("Uninstall failed: no such package", True)
    with patch.dict(admin._job, state="running"):  # one the admin page started
        text, failed = call(client, "install_module", {"package": "mirrordash-bingo"})
    assert failed and "Another install" in text
    admin._job.update(state="idle")


def test_updates_take_only_what_can_be_taken(client):
    updates = [{"package_name": "mirrordash-a", "current_version": "1.0", "latest_version": "1.1", "target": "a@v1.1", "needs": None},
               {"package_name": "mirrordash-b", "current_version": "1.0", "latest_version": "2.0", "target": "b@v2.0",
                "needs": "needs MirrorDash 0.30"}]
    with patch("mirrordash_core.features.modules.service.module_updates", new_callable=AsyncMock, return_value=(updates, None)), \
         patch("mirrordash_core.features.modules.service.update_modules", new_callable=AsyncMock,
               return_value={"status": "success", "updated": ["a@v1.1"]}) as update, \
         patch("mirrordash_core.features.modules.service.guard.note"):
        listed, _ = call(client, "check_module_updates")
        assert [found["latest"] for found in listed] == ["1.1", "2.0"] and listed[1]["needs"]
        assert call(client, "update_modules")[0]["updated"] == ["a@v1.1"]
    update.assert_awaited_once_with("a@v1.1")  # not the one that needs a newer MirrorDash
    admin_idle()


def admin_idle():
    from mirrordash_core import admin
    admin._job.update(state="idle")


def test_global_settings_are_checked_and_taken_at_once(client):
    from mirrordash_core.features.modules.client import module_host
    schema = {"properties": {"language": {"type": "string", "enum": ["en", "sv"]}, "timezone": {"type": "string"}}}
    with patch("mirrordash_core.features.settings.globals_schema.get_globals_schema", new_callable=AsyncMock, return_value=schema), \
         patch("mirrordash_core.features.mcp.tools.save_config") as save, \
         patch("mirrordash_core.host.apply_system_timezone", new_callable=AsyncMock) as timezone, \
         patch("mirrordash_core.screen.manager.broadcast", new_callable=AsyncMock), \
         patch.object(module_host, "reload_modules", new_callable=AsyncMock):
        assert call(client, "get_global_settings")[0]["schema"] == schema["properties"]
        assert call(client, "update_global_settings", {"settings": {"city": "Lund"}})[1]  # not a global setting
        assert call(client, "update_global_settings", {"settings": {"language": "xx"}})[1]  # not one of its choices
        save.assert_not_called()
        assert not call(client, "update_global_settings", {"settings": {"language": "sv", "timezone": "Europe/Stockholm"}})[1]
    assert save.call_args.args[0]["globals"] == {"language": "sv", "timezone": "Europe/Stockholm"}
    timezone.assert_awaited_once_with("Europe/Stockholm")


def test_restarts(client):
    with patch("mirrordash_core.host.run_restart", new_callable=AsyncMock) as restart:
        assert call(client, "restart_app") == ({"restarting": "app"}, False)
    restart.assert_awaited_once()
    with patch("mirrordash_core.host.sudo_allowed", new_callable=AsyncMock, return_value=False):
        assert call(client, "reboot_mirror")[1]
    with patch("mirrordash_core.host.sudo_allowed", new_callable=AsyncMock, return_value=True), \
         patch("mirrordash_core.host.reboot_system", new_callable=AsyncMock) as reboot:
        assert call(client, "reboot_mirror") == ({"restarting": "mirror"}, False)
    reboot.assert_awaited_once()


def test_admin_turns_mcp_on_and_off():
    saved = {}

    def save(new):
        saved.clear()
        saved.update(new)
    app.dependency_overrides[require_api_key] = lambda: None
    try:
        with patch("mirrordash_core.features.mcp.routes.load_config", side_effect=lambda: dict(saved)), \
             patch("mirrordash_core.features.mcp.routes.save_config", side_effect=save):
            client = TestClient(app)
            assert "MCP is off" in client.get("/admin/panels/system/mcp").text
            token = client.post("/admin/panels/system/mcp/create").text.split('id="mcp-token-value"')[1].split('value="')[1].split('"')[0]
            assert saved["mcp"]["hash"] == token_hash(token)  # only the hash is kept
            assert token not in client.get("/admin/panels/system/mcp").text  # shown once
            assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                               headers={"Authorization": f"Bearer {token}"}).status_code == 200
            client.post("/admin/panels/system/mcp/remove")
            assert "mcp" not in saved
    finally:
        app.dependency_overrides.clear()


def test_the_screenshot_is_an_image(client):
    with patch("mirrordash_core.features.mcp.screenshot.screenshot", return_value=b"\x89PNG-bytes") as taken:
        result = rpc(client, "tools/call", {"name": "get_screenshot", "arguments": {}}).json()["result"]
    taken.assert_called_once_with(2)
    assert result["content"] == [{"type": "image", "data": "iVBORy1ieXRlcw==", "mimeType": "image/png"}]


def test_updates_are_checked_and_the_app_updated(client):
    app = {"current_version": "0.21.5.post2", "latest_version": "0.21.5.post3", "update_available": True, "needs_python": None}
    with patch("mirrordash_core.features.updates.service.check_core_update", AsyncMock(return_value=app)), \
         patch("mirrordash_core.features.updates.service.check_os_update", AsyncMock(return_value={"supported": False})):
        answer, failed = call(client, "check_updates")
        assert not failed and answer["app"]["update_available"] and answer["os"] == {"supported": False}
        with patch("mirrordash_core.features.updates.service.update_core", AsyncMock(return_value={"status": "success"})) as update:
            answer, failed = call(client, "update_app")
        assert not failed and answer == {"status": "success"}
        update.assert_awaited_once_with(())


def test_no_update_is_said(client):
    app = {"current_version": "1", "latest_version": "1", "update_available": False, "needs_python": None}
    with patch("mirrordash_core.features.updates.service.check_core_update", AsyncMock(return_value=app)), \
         patch("mirrordash_core.features.updates.service.check_os_update", AsyncMock(return_value={"supported": True, "update_available": False, "installed_build": "x"})):
        answer, failed = call(client, "update_app")
        assert failed and "already the newest" in answer
        answer, failed = call(client, "update_os")
        assert failed and "no newer OS" in answer
