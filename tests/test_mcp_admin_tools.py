"""The MCP tools for the rest of the admin page (mcp/*_tools.py): they call what the admin page calls, check what
an assistant may send, and the bytes go through one-time links."""
import io
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from mirrordash_core.app import app
from mirrordash_core.features.mcp import file_links, protocol
from tests import test_mcp
from tests.test_mcp import AUTH

client = pytest.fixture(test_mcp.client.__wrapped__)  # the same mirror as test_mcp.py's


def call(client, name, arguments=None):
    result = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                       "params": {"name": name, "arguments": arguments or {}}}, headers=AUTH).json()["result"]
    text = result["content"][0]["text"]
    return (text if result.get("isError") else json.loads(text)), result.get("isError", False)


def test_every_admin_page_feature_is_a_tool():
    for name in ("get_system_settings", "update_system_settings", "shutdown_mirror", "factory_reset", "create_backup",
                 "restore_backup", "set_mqtt", "set_matter", "connect_wifi", "change_admin_password", "add_device",
                 "move_module_instance", "get_setting_choices", "set_module_permissions", "discover_modules",
                 "get_module_upload_link", "list_notifications", "resume_modules", "set_mcp_token"):
        assert name in protocol.TOOLS, name
    described = {tool.name: tool.description()["annotations"] for tool in protocol.TOOLS.values()}
    assert described["factory_reset"]["destructiveHint"] and not described["list_backups"]["destructiveHint"]


def test_the_factory_reset_needs_reset_typed(client):
    with patch("mirrordash_core.features.settings.routes.reset_mirror", new_callable=AsyncMock) as reset:
        assert call(client, "factory_reset")[1]
        assert call(client, "factory_reset", {"confirm": "yes"})[1]
        reset.assert_not_awaited()


def test_system_settings_are_the_admin_pages(client):
    with patch("mirrordash_core.features.settings.system_settings.update_system_settings", new_callable=AsyncMock) as save:
        assert call(client, "update_system_settings", {"settings": {"hostname": "x"}})[1]
        save.assert_not_awaited()
        answer, failed = call(client, "update_system_settings", {"settings": {"ssh": True, "pi_password": "longenough"}})
    assert not failed and answer == {"changed": ["ssh"]}  # the password isn't said back
    save.assert_awaited_once_with(settings={"ssh": True, "pi_password": "longenough"})


def test_mqtt_is_saved_as_the_card_saves_it(client):
    with patch("mirrordash_core.features.mqtt.routes.save_broker", new_callable=AsyncMock) as save:
        call(client, "set_mqtt", {"host": "broker.lan", "control_screen": True,
                                  "modules": {"weather-1": {"share": True, "control": ["message"]}}})
    form = save.await_args.args[0]
    assert form["host"] == "broker.lan" and form["control_screen"] == "on" and form["control_modules"] == ""
    assert form["share"] == {"weather-1": "on"} and form["control"] == {"weather-1": ["message"]}


def test_a_device_is_checked_before_it_is_saved(client):
    with patch("mirrordash_core.features.hardware.routes.save_devices", new_callable=AsyncMock,
               return_value=(True, None)) as save:
        assert call(client, "add_device", {"type": "toaster"})[1]
        save.assert_not_awaited()
        answer, failed = call(client, "add_device", {"type": "button", "pin": 17})
    assert not failed and answer["restart_needed"]
    assert save.await_args.args[1][-1] == {"type": "button", "pin": 17, "actions": {
        "single": "none", "double": "none", "triple": "none", "long": "none"}, "long_press": 1.5}


def test_a_link_works_once_and_only_for_its_kind(client, tmp_path):
    upload = tmp_path / "upload.mirror"
    link = call(client, "get_backup_upload_link")[0]
    assert link["method"] == "POST"
    raw = TestClient(app)  # no MCP token: the link is the permission
    with patch("mirrordash_core.features.backup.service.temp_upload", return_value=str(upload)):
        assert raw.get(link["path"]).status_code == 404  # an upload link doesn't download
        assert raw.post(link["path"], files={"file": ("b.mirror", io.BytesIO(b"zip"))}).status_code == 200
        assert raw.post(link["path"], files={"file": ("b.mirror", io.BytesIO(b"again"))}).status_code == 404
    assert upload.read_bytes() == b"zip"
    assert raw.get("/mcp/transfer/made-up").status_code == 404


def test_an_automatic_backup_never_gets_a_download_link(client):
    with patch("mirrordash_core.features.backup.service.downloadable", return_value=False):
        text, failed = call(client, "get_backup_download_link", {"filename": "x.mirror"})
    assert failed and "automatic" in text


@pytest.fixture(autouse=True)
def no_links_left():
    yield
    file_links._links.clear()
