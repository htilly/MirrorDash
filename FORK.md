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
| `add_module_instance`, `remove_module_instance` | Put an installed module on the screen with its settings, or take an instance off |
| `set_module_enabled`, `update_module_settings` | Turn an instance on or off; change its settings, checked as the admin page checks them |
| `control_module` | Set what a module exposes for control (a text, a switch, a select ...) |
| `list_installed_modules`, `check_module_updates` | The modules installed, and the ones with a newer release |
| `install_module`, `update_modules`, `uninstall_module` | As the admin page does them, one at a time; the app restarts after each |
| `get_global_settings`, `update_global_settings` | The settings every module inherits: language, time zone, place, units, the cards' size ... |
| `check_updates`, `update_app`, `update_os` | Whether there is a newer MirrorDash (this fork) or OS; install it. `update_os` only starts the 10-30 minutes |
| `get_screenshot` | A PNG of the screen as people see it (wlr-screencopy on labwc, in plain Python: `screenshot.py`) |
| `restart_app`, `reboot_mirror` | Restart the app, or the whole mirror |
| `get_logs` | The last lines of the app's, the modules' or the system's log |
| `move_module_instance`, `set_module_permissions` | An instance up or down at its place; a module's scripts, automatic updates and test versions |
| `discover_modules`, `get_module_notes` | The modules there are to install, and an installed one's release notes |
| `get_setting_choices`, `preview_module` | What a list, search or fields setting can be (from the module); the card with unsaved settings |
| `list_module_files`, `get_module_upload_link`, `delete_module_file` | A files setting's photos: listed, uploaded over a one-time link, deleted |
| `get_system_settings`, `update_system_settings` | Rotation, resolution, volume, SSH and the `pi` password, the update switches, the screen's schedule, timeout, fade and TV control |
| `set_usb`, `reload_screen`, `shutdown_mirror` | USB on or off, the screen's page reloaded, the mirror shut down |
| `set_dev_logging`, `clear_dev_log`, `rebuild_app`, `factory_reset` | Developer logging; reinstalling MirrorDash; the reset, only with `confirm: "RESET"` |
| `list_backups`, `create_backup`, `delete_backup`, `restore_backup` | Backups, as the Backup tab makes and restores them |
| `get_backup_download_link`, `get_backup_upload_link` | One-time links (`/mcp/transfer/<token>`, ten minutes) for a backup's bytes |
| `list_saved_logs`, `get_saved_log`, `delete_saved_logs`, `get_diagnostics` | The logs saved when something failed, and the diagnostics report |
| `list_notifications`, `mark_notifications_read`, `get_health`, `resume_modules` | The bell; the Dashboard's health; modules paused for crashing back on |
| `get_devices`, `add_device`, `remove_device`, `set_button_actions` | The sensors and inputs on the GPIO header, and what a button's presses do |
| `get_integrations`, `set_mqtt`, `turn_mqtt_off`, `set_matter` | MQTT (Home Assistant) and Matter |
| `set_github_token`, `set_api_token`, `set_mcp_token` | The tokens; a new MCP token ends the one in use |
| `get_wifi`, `connect_wifi`, `change_admin_password` | The network the mirror is on and a change of it; the admin password, given the current one |

Everything the admin page does is a tool. The ones that can't be undone or open the mirror (SSH, a reset, a restore, deleting, the tokens) are marked `destructiveHint`, so an assistant asks before it runs them. Only the admin page turns MCP on: a token can't be made without one.

The token is its own, not the API's: it can do everything the admin page can, so a system holding the API token doesn't get that. Like the API's it travels unencrypted on the home network. The protocol is written out in `protocol.py` (JSON-RPC over one POST per message, no stream, no session) instead of taking the `mcp` package into the core's venv on the Pi.

## GitHub token

Unauthenticated, GitHub's API allows 60 requests an hour per public IP address, shared by everything on
the home network; installing a module from GitHub, the update checks (modules, the app from this fork's
releases, the OS) and the community module list all draw on it. *Settings > GitHub* takes a token of the
owner's: 5000 an hour. A fine-grained token with public repositories, read-only, and no permissions is enough.

- It is checked with GitHub (`/rate_limit`) before it is saved, and the card shows what is left this hour.
- It is sent only to `https://api.github.com/` (`github_token.py`: `fetch_json_cached`, the module
  install's release lookup and the module search); never to a download or any other host, nor along a redirect.
- An expired or withdrawn token (GitHub answers 401) is left out and the request made again without it.
- It is a secret in the config: a backup without a password leaves it out (`secret_settings.py`).

## Releasing the fork

Don't use `scripts/release.py`: it publishes to PyPI. A fork release is a GitHub release whose tag is the version in `pyproject.toml`; `fork-release.yml` runs the tests and attaches the wheel, and mirrors running the fork are then offered it under *Settings → Check for Updates* (and install it at night, if set to).

1. Take upstream in: `git fetch upstream && git rebase upstream/master` (once: `git remote add upstream https://github.com/Menturan/MirrorDash`).
2. Set the version in `pyproject.toml`, and the same in `uv.lock` (the `mirrordash` package's `version`), to upstream's with `.postN`: `0.21.5.post1`, the next one from the same upstream version `0.21.5.post2`. That sorts above the upstream version it was made from and below upstream's next.
3. Push to `master`, then `gh release create v0.21.5.post1 --repo htilly/MirrorDash --title v0.21.5.post1 --notes "..."` (`--prerelease` for a test version: only mirrors with *Test versions* on are offered it).

GitHub Actions must be turned on for the fork (the *Actions* tab asks once).

## Moving a mirror to the fork

Once, over SSH as `pi` (turn SSH on in the admin page; the app's venv is on `/storage`, which is kept):

```bash
uv pip install --python /storage/mirrordash/venv "mirrordash @ https://github.com/htilly/MirrorDash/releases/download/v0.21.5.post2/mirrordash-0.21.5.post2-py3-none-any.whl"
sudo reboot
```

A key put in `pi`'s `~/.ssh/authorized_keys` (`ssh-copy-id`) is gone at the next reboot: the root is read-only and only `/storage` is kept. A key that stays is root's, on the card's AUTOBOOT partition: [RELEASING.md](RELEASING.md#root-on-your-own-mirror).

To go back to upstream: the same with plain `mirrordash`, as in [RELEASING.md](RELEASING.md#updating-mirrors).

## What to know

- **Safe mode runs upstream.** When the app doesn't start, the mirror runs the copy in the OS image, which is upstream's: its *Check for Updates* asks PyPI and would install upstream, and its rebuild can't find a fork version. Reinstall the fork over SSH as above.
- **A rebase can conflict** in `service.py` and in the update tests of `tests/test_api_admin.py` when upstream changes how the app updates. `features/mcp/`, `source.py` and `tests/test_mcp.py` are new files and never do.
