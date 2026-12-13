# SPDX-License-Identifier: AGPL-3.0-only
"""Where this fork's app comes from: the GitHub releases of REPOSITORY, not PyPI (PyPI's `mirrordash` is
upstream's, which would replace the fork at the next update).

A release `vX.Y.Z` (no `-os`: those are OS images) holds the app's wheel, attached by
.github/workflows/fork-release.yml. The newest one is the update; it is installed straight from the
release, as a direct URL. Versions are upstream's with `.postN` (0.21.5.post1): above the upstream version
they were made from, below the next one. The OS still comes from upstream (RELEASES_URL in service.py)."""

import base64
import tomllib

from mirrordash_core.config import version_key
from mirrordash_core.fetch import fetch_json_cached, rate_limit_reset

REPOSITORY = "htilly/MirrorDash"
# ponytail: the newest 20 releases only; an app release further back than 20 test versions isn't found
RELEASES_URL = f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=20"
PYPROJECT_URL = f"https://api.github.com/repos/{REPOSITORY}/contents/pyproject.toml?ref=v{{version}}"
GITHUB_JSON = {"Accept": "application/vnd.github+json"}


def wheel_name(version: str) -> str:
    return f"mirrordash-{version}-py3-none-any.whl"


def requirement(version: str) -> str:
    """What `uv pip install` takes for this version: the wheel of its release."""
    return f"mirrordash @ https://github.com/{REPOSITORY}/releases/download/v{version}/{wheel_name(version)}"


def newest_version(releases: list, prerelease: bool) -> str | None:
    """The newest app version among GitHub releases: a `v` tag without `-os` whose wheel is attached.
    Pre-releases count only on mirrors with Test versions on; drafts never."""
    versions = []
    for release in releases:
        tag = release.get("tag_name") if isinstance(release, dict) else None
        if not isinstance(tag, str) or not tag.startswith("v") or "-os" in tag:
            continue
        if release.get("draft") or (release.get("prerelease") and not prerelease):
            continue
        version = tag[1:]
        if any(isinstance(asset, dict) and asset.get("name") == wheel_name(version) for asset in release.get("assets") or []):
            versions.append(version)
    return max(versions, key=version_key, default=None)


async def newest_release(prerelease: bool) -> tuple[str, str | None]:
    """(the newest version, the Python it requires). RuntimeError, with words for the owner, when GitHub
    doesn't answer or holds no release."""
    # An answer may be a minute old, as for the OS bundle: checking again and again can't use up GitHub's 60 an hour
    releases = await fetch_json_cached(RELEASES_URL, headers=GITHUB_JSON, max_age=60)
    if not isinstance(releases, list):
        if rate_limit_reset(RELEASES_URL) is not None:
            raise RuntimeError("GitHub's limit for update checks from your network is used up (60 an hour). Try again later.")
        raise RuntimeError("GitHub didn't answer. Check the mirror's internet connection, or try again in a while.")
    version = newest_version(releases, prerelease)
    if version is None:
        raise RuntimeError(f"No release of {REPOSITORY} holds the app yet.")
    return version, await _requires_python(version)


async def _requires_python(version: str) -> str | None:
    """requires-python of the release's pyproject.toml; None when it can't be read (the install then says so)."""
    answer = await fetch_json_cached(PYPROJECT_URL.format(version=version), headers=GITHUB_JSON)
    try:
        project = tomllib.loads(base64.b64decode(answer["content"]).decode("utf-8"))["project"]
        return project.get("requires-python")
    except (TypeError, KeyError, ValueError):
        return None
