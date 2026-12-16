"""The owner's GitHub token goes with requests to GitHub's API and nowhere else, never stands in the way of
them, and is saved only once GitHub has taken it."""
import io
import urllib.error
import urllib.request
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from mirrordash_core import github_token
from mirrordash_core.admin import require_api_key
from mirrordash_core.app import app
from mirrordash_core.features.backup.secret_settings import SECRET_CONFIG_ENTRIES
from mirrordash_core.features.github import routes

API = "https://api.github.com/repos/a/b/releases/latest"
LIMIT = {"limit": 5000, "remaining": 4999, "reset": 1765740000}


def sent(url, saved="github_pat_x", codes=()):
    """The Authorization of every request urlopen makes for url, GitHub answering with the error codes first."""
    seen, codes = [], list(codes)

    def answer(request, timeout):
        seen.append(request.get_header("Authorization"))
        if codes:
            raise urllib.error.HTTPError(url, codes.pop(0), "no", {}, io.BytesIO())

    with patch.object(github_token, "load_config", return_value={"github": {"token": saved}} if saved else {}), \
         patch("urllib.request.urlopen", side_effect=answer):
        try:
            github_token.urlopen(urllib.request.Request(url), timeout=1)
        except urllib.error.HTTPError as e:
            seen.append(e.code)
    return seen


def test_the_token_goes_only_to_githubs_api():
    assert sent(API) == ["Bearer github_pat_x"]
    assert sent(API, saved="") == [None]
    for url in ("https://github.com/a/b/releases/download/v1/x.whl", "https://pypi.org/pypi/x/json",
                "https://api.github.com.example.com/x"):
        assert sent(url) == [None]


def test_an_expired_token_is_left_out_and_other_errors_are_not_asked_again():
    assert sent(API, codes=[401]) == ["Bearer github_pat_x", None]
    assert sent(API, codes=[403]) == ["Bearer github_pat_x", 403]
    assert sent(API, saved="", codes=[401]) == [None, 401]


def test_a_redirect_does_not_carry_the_token():
    request = urllib.request.Request(API)
    with patch.object(github_token, "github_token", return_value="github_pat_x"), patch("urllib.request.urlopen"):
        github_token.urlopen(request, timeout=1)
    moved = urllib.request.HTTPRedirectHandler().redirect_request(request, None, 302, "Found", {}, "https://example.com/x")
    assert request.has_header("Authorization") and not moved.has_header("Authorization")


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
