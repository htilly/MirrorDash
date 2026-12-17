# SPDX-License-Identifier: AGPL-3.0-only
"""The project's hardware report (a GitHub discussion form) filled in with what the mirror knows: the Pi, its
RAM, the screen and the versions. The owner sees it on GitHub and sends it, the mirror sends nothing."""

import re
from pathlib import Path
from urllib.parse import urlencode

from mirrordash_core.config import get_core_version
from mirrordash_core.host import installed_os_build, installed_os_version, run_command

# The form's fields: .github/DISCUSSION_TEMPLATE/hardware-reports.yml in Menturan/MirrorDash. GitHub fills in
# the title and the text fields from the address, not the dropdowns (the Pi, the connection): those the owner picks.
FORM_URL = "https://github.com/Menturan/MirrorDash/discussions/new"
MODEL_FILE = Path("/proc/device-tree/model")
MEMINFO_FILE = Path("/proc/meminfo")
RAM_SIZES_GB = (0.5, 1, 2, 4, 8, 16)


def read(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip("\x00\n ")
    except OSError:
        return ""


def ram_size(meminfo: str) -> str:
    """The RAM the Pi is sold with: MemTotal is a little less (the firmware and the GPU keep some)."""
    found = re.search(r"^MemTotal:\s+(\d+)", meminfo, re.MULTILINE)
    if not found:
        return ""
    total_gb = int(found[1]) / 1024 / 1024
    size = next((size for size in RAM_SIZES_GB if total_gb <= size), RAM_SIZES_GB[-1])
    return "512 MB" if size == 0.5 else f"{size} GB"


def screen_name(randr: str) -> str:
    """Make and model of the first screen in use, from wlr-randr's output (never its serial number)."""
    for block in re.split(r"\n(?=\S)", randr):
        fields = dict(re.findall(r"^\s+(Make|Model|Enabled): (.*)$", block, re.MULTILINE))
        if fields.get("Enabled") == "yes":
            return f"{fields.get('Make', '')} {fields.get('Model', '')}".strip()
    return ""


def form_url(model: str, meminfo: str, randr: str, versions: str) -> str:
    screen = screen_name(randr)
    fields = {"category": "hardware-reports", "title": f"[Hardware] {model or 'Raspberry Pi'}, {screen or 'screen'}",
              "ram": ram_size(meminfo), "screen": screen, "version": versions}
    return f"{FORM_URL}?{urlencode({key: value for key, value in fields.items() if value})}"


async def report_url() -> str:
    _, randr, _ = await run_command("wlr-randr")
    system = installed_os_version() or (f"build {build}" if (build := installed_os_build()) else "")
    versions = get_core_version() + (f", system {system}" if system else "")
    return form_url(read(MODEL_FILE), read(MEMINFO_FILE), randr, versions)


if __name__ == "__main__":  # the check: python -m mirrordash_core.features.settings.hardware_report
    from urllib.parse import parse_qs, urlparse
    randr = ('DSI-1 "Unknown"\n  Enabled: no\nHDMI-A-1 "Samsung S24D300 (HDMI-A-1)"\n  Make: Samsung Electric Company\n'
             "  Model: S24D300\n  Serial: H4ZH\n  Enabled: yes\n")
    query = parse_qs(urlparse(form_url("Raspberry Pi 3 Model B Rev 1.2", "MemTotal:  944000 kB\n", randr, "0.21.5")).query)
    assert query["title"] == ["[Hardware] Raspberry Pi 3 Model B Rev 1.2, Samsung Electric Company S24D300"]
    assert query["ram"] == ["1 GB"] and query["screen"] == ["Samsung Electric Company S24D300"]
    assert "H4ZH" not in str(query) and query["version"] == ["0.21.5"]
    query = parse_qs(urlparse(form_url("", "MemTotal: 3900000 kB", "", "x")).query)
    assert query["ram"] == ["4 GB"] and "screen" not in query and query["title"] == ["[Hardware] Raspberry Pi, screen"]
    print("ok")
