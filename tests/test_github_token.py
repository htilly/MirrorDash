"""Fork: the owner's GitHub token goes with requests to GitHub's API, and nowhere else; the card checks it before saving."""
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from mirrordash_core import github_token as token
from mirrordash_core.admin import require_api_key
from mirrordash_core.app import app
from mirrordash_core.features.backup.secret_settings import SECRET_CONFIG_ENTRIES
from mirrordash_core.features.github import routes

LIMIT = {"limit": 5000, "remaining": 4999, "reset": 1765740000}


def test_the_token_goes_only_to_githubs_api():
    with patch.object(token, "load_config", return_value={"github": {"token": "github_pat_x"}}):
        assert token.github_headers("https://api.github.com/repos/a/b/releases/latest") == {"Authorization": "Bearer github_pat_x"}
        assert token.github_headers("https://github.com/a/b/releases/download/v1/x.whl") == {}
        assert token.github_headers("https://pypi.org/pypi/x/json") == {}
        assert token.github_headers("https://api.github.com.example.com/x") == {}
    with patch.object(token, "load_config", return_value={}):
        assert token.github_headers("https://api.github.com/rate_limit") == {}


def test_a_plain_backup_leaves_it_out():
    assert ("github", "token") in SECRET_CONFIG_ENTRIES


@pytest.fixture
def client():
    stored = {}
    app.dependency_overrides[require_api_key] = lambda: None
    with patch.object(routes, "load_config", side_effect=lambda: dict(stored)), \
         patch.object(routes, "save_config", side_effect=lambda c: (stored.clear(), stored.update(c))):
        yield TestClient(app), stored
    app.dependency_overrides.clear()


def test_a_token_github_takes_is_saved(client):
    client, stored = client
    with patch.object(routes, "check", AsyncMock(return_value=(LIMIT, ""))) as check:
        answer = client.post("/admin/panels/system/github/save", data={"token": " github_pat_good "})
    assert answer.status_code == 200 and "5000 requests an hour" in answer.headers["hx-trigger-after-swap"]
    assert stored["github"]["token"] == "github_pat_good"
    check.assert_any_await("github_pat_good")
    assert "github_pat_good" not in answer.text  # never shown again


def test_a_token_github_refuses_is_not_saved(client):
    client, stored = client
    with patch.object(routes, "check", AsyncMock(return_value=(None, "GitHub refused the token: it is wrong or has expired."))):
        answer = client.post("/admin/panels/system/github/save", data={"token": "github_pat_bad"})
    assert "github" not in stored and "refused" in answer.text
    answer = client.post("/admin/panels/system/github/save", data={"token": "two words"})
    assert "github" not in stored


def test_the_token_is_removed(client):
    client, stored = client
    stored["github"] = {"token": "github_pat_x", "saved": "2026-12-14"}
    with patch.object(routes, "check", AsyncMock(return_value=(LIMIT, ""))):
        client.post("/admin/panels/system/github/remove")
    assert "github" not in stored
