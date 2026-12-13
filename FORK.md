# This fork

A fork of [Menturan/MirrorDash](https://github.com/Menturan/MirrorDash) with two changes. Everything else is upstream's, and its documents apply.

| Change | Where | Why |
| :--- | :--- | :--- |
| **MCP**: an AI assistant runs the mirror | `mirrordash_core/features/mcp/`, one line in `app.py`, one in `admin_config.html` | Upstream wants no MCP endpoint in the core before 1.0 ([discussion 6](https://github.com/Menturan/MirrorDash/discussions/6)) |
| **The app updates from this fork's GitHub releases**, not PyPI | `mirrordash_core/features/updates/source.py`, `service.py`, `.github/workflows/fork-release.yml` | PyPI's `mirrordash` is upstream's: the next update would replace the fork |

The OS still comes from upstream: its update bundles are signed with upstream's key, and nothing here changes the OS.

Ideas that may be proposed upstream one day are collected in [UPSTREAM.md](UPSTREAM.md); nothing there has been sent.

## MCP

Off until a token is made: admin page, *Settings* → *MCP* → **Create Token**. The assistant then reaches the mirror at `http://mirrordash.local/mcp` with `Authorization: Bearer <token>`. In Claude Code:

```bash
claude mcp add --transport http mirrordash http://mirrordash.local/mcp --header "Authorization: Bearer <token>"
```

| Tool | What it does |
| :--- | :--- |
| `get_status` | Version, uptime, screen, brightness, privacy mode, running modules, sensors |
| `set_screen`, `set_brightness`, `set_privacy` | The screen on or off, its brightness, privacy mode |
| `list_modules` | Every module instance: on or off, running, its settings (no secrets), what it exposes |
| `get_module_settings_schema` | The settings a module takes |
| `set_module_enabled`, `update_module_settings` | Turn an instance on or off; change its settings, checked as the admin page checks them |
| `control_module` | Set what a module exposes for control (a text, a switch, a select ...) |
| `get_logs` | The last lines of the app's, the modules' or the system's log |

Not there yet: adding, removing, installing and updating modules, the global settings (language, location), restarts.

The token is its own, not the API's: it can change module settings and read the logs, so a system holding the API token doesn't get that. Like the API's it travels unencrypted on the home network. The protocol is written out in `protocol.py` (JSON-RPC over one POST per message, no stream, no session) instead of taking the `mcp` package into the core's venv on the Pi.

## Releasing the fork

Don't use `scripts/release.py`: it publishes to PyPI. A fork release is a GitHub release whose tag is the version in `pyproject.toml`; `fork-release.yml` runs the tests and attaches the wheel, and mirrors running the fork are then offered it under *Settings → Check for Updates* (and install it at night, if set to).

1. Take upstream in: `git fetch upstream && git rebase upstream/master` (once: `git remote add upstream https://github.com/Menturan/MirrorDash`).
2. Set the version in `pyproject.toml`, and the same in `uv.lock` (the `mirrordash` package's `version`), to upstream's with `.postN`: `0.21.5.post1`, the next one from the same upstream version `0.21.5.post2`. That sorts above the upstream version it was made from and below upstream's next.
3. Push to `master`, then `gh release create v0.21.5.post1 --repo htilly/MirrorDash --title v0.21.5.post1 --notes "..."` (`--prerelease` for a test version: only mirrors with *Test versions* on are offered it).

GitHub Actions must be turned on for the fork (the *Actions* tab asks once).

## Moving a mirror to the fork

Once, over SSH (turn SSH on in the admin page; the app's venv is on `/storage`, which is kept):

```bash
sudo -u pi HOME=/home/pi /home/pi/.local/bin/uv pip install --python /storage/mirrordash/venv "mirrordash @ https://github.com/htilly/MirrorDash/releases/download/v0.21.5.post1/mirrordash-0.21.5.post1-py3-none-any.whl"
sudo reboot
```

To go back to upstream: the same with plain `mirrordash`, as in [RELEASING.md](RELEASING.md#updating-mirrors).

## What to know

- **Safe mode runs upstream.** When the app doesn't start, the mirror runs the copy in the OS image, which is upstream's: its *Check for Updates* asks PyPI and would install upstream, and its rebuild can't find a fork version. Reinstall the fork over SSH as above.
- **A rebase can conflict** in `service.py` and in the update tests of `tests/test_api_admin.py` when upstream changes how the app updates. `features/mcp/`, `source.py` and `tests/test_mcp.py` are new files and never do.
