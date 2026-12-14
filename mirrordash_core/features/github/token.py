# SPDX-License-Identifier: AGPL-3.0-only
"""The owner's GitHub token, sent with the mirror's requests to GitHub's API (fork only, FORK.md).

Without one, GitHub allows 60 requests an hour per public IP address, shared by everything on the home
network: installing a module from GitHub, the update checks for the modules, the app and the OS, and
the community module list. With one, 5000 an hour, the account's own. A token with no permissions (a
fine-grained token, public repositories, read-only) is enough: every repository asked is public.

It is a secret in the config (backup/secret_settings.py) and only ever sent to api.github.com."""

from mirrordash_core.config import load_config

API_HOST = "https://api.github.com/"


def github_token() -> str:
    token = load_config().get("github", {}).get("token")
    return token if isinstance(token, str) else ""


def github_headers(url: str) -> dict:
    """{"Authorization": "Bearer <token>"} for a request to GitHub's API when a token is saved, else {}:
    never for any other host."""
    if not url.startswith(API_HOST) or not (token := github_token()):
        return {}
    return {"Authorization": f"Bearer {token}"}
