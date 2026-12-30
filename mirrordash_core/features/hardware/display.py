# SPDX-License-Identifier: AGPL-3.0-only
"""The screen and the sound: resolution, rotation, brightness, volume and power.

The mirror runs Wayland (labwc), where wlr-randr sets the screen; the xrandr and xset steps are for a
development machine on X11. Every step tries its tools in turn and gives up quietly when none is there."""

import asyncio
import glob
import logging
import re

from mirrordash_core.config import load_config
from mirrordash_core.host import run_command
from mirrordash_core.screen import manager

logger = logging.getLogger("mirrordash.core.hardware")

# What a headless development machine offers, where no tool lists the screen's own modes
COMMON_RESOLUTIONS = ["1920x1080", "1280x720", "1024x768", "800x600", "1080x1920", "720x1280"]
# The ALSA mixer controls tried in turn when there is no PipeWire/PulseAudio: names differ per sound card
ALSA_VOLUME_CONTROLS = ["Master", "PCM", "Speaker", "HDMI", "Headphone", "Audio Out"]  # PCM: the Pi's 3.5 mm jack
# The admin page's rotation names as wlr-randr's --transform values
WAYLAND_TRANSFORM_FOR_ROTATION = {"normal": "normal", "left": "90", "inverted": "180", "right": "270"}
# Times in a row the rotation and resolution are set on a screen that doesn't show them: one that can't
# (a resolution it doesn't have) isn't set, with a flicker, every few seconds
RESTORE_TRIES = 3
# How long the screen is off, times the try, for the page's window to take the turned size
SECONDS_OFF_TO_RESIZE = 3
# At boot the settings are applied while the compositor may still be starting: wait this long for it
SECONDS_TO_WAIT_FOR_WAYLAND = 60


async def get_available_resolutions() -> list[str]:
    """The screen's resolutions, largest first, after "auto"; common ones when no screen tool answers."""
    resolutions = set()
    for screen_tool in ("xrandr", "wlr-randr"):
        exit_code, output, _ = await run_command(screen_tool)
        if exit_code == 0:
            resolutions |= set(re.findall(r"^\s*(\d+x\d+)", output, re.MULTILINE))
    if not resolutions:
        return ["auto", *COMMON_RESOLUTIONS]

    def pixel_count(resolution: str) -> int:
        width, height = resolution.split("x")
        return int(width) * int(height)

    return ["auto", *sorted(resolutions, key=pixel_count, reverse=True)]


# False once neither a backlight nor DDC/CI took the brightness (the admin page then says so).
# None: not tried yet since the app started.
brightness_supported: bool | None = None


async def apply_brightness(brightness: int) -> bool:
    """Set the screen brightness (10-100 %). A DSI screen has a backlight device; an HDMI screen
    can only be asked over DDC/CI, which many monitors accept but not all, and TVs mostly don't."""
    global brightness_supported
    # The trust boundary: the sudo rule lets ddcutil through only for a whole number from 10 to 100
    brightness = max(10, min(100, int(brightness)))
    brightness_supported = await _set_backlight(brightness) or await _set_ddc_brightness(brightness)
    return brightness_supported


async def _set_backlight(brightness: int) -> bool:
    brightness_files = glob.glob("/sys/class/backlight/*/brightness")
    max_brightness_files = glob.glob("/sys/class/backlight/*/max_brightness")
    if not (brightness_files and max_brightness_files):
        return False
    try:
        with open(max_brightness_files[0]) as f:
            max_value = int(f.read().strip())
        target_value = int((brightness / 100.0) * max_value)
        # Writable for the video group (udev: 90-mirrordash-backlight.rules), so no sudo
        with open(brightness_files[0], "w") as f:
            f.write(f"{target_value}\n")
    except Exception as e:
        logger.warning(f"Failed to write to backlight device {brightness_files[0]}: {e}")
        return False
    logger.info(f"Applied hardware brightness {target_value}/{max_value} via {brightness_files[0]}")
    return True


async def _set_ddc_brightness(brightness: int) -> bool:
    # ponytail: VCP 0x10 is written as a percentage; nearly every monitor's maximum is 100. One
    # with another maximum would need `ddcutil getvcp 10` first to scale the value.
    # --noverify: no read-back, so a slider step is quick and a screen that reads back late or rounded
    # isn't taken for one without DDC/CI. ddcutil 2.1/2.2 verifies anyway and logs "Both --verify and
    # --noverify specified" (its own bug, fixed upstream after 2.2).
    exit_code, _, error_output = await run_command(
        "sudo", "-n", "ddcutil", "--noverify", "setvcp", "10", str(brightness), timeout=10)
    if exit_code != 0:
        reason = (error_output.strip().splitlines() or ["no answer"])[-1]  # ddcutil's verdict comes last
        logger.warning(f"The screen doesn't take brightness over HDMI (DDC/CI): {reason}")
        return False
    logger.info(f"Applied HDMI brightness {brightness}% via DDC/CI")
    return True


async def apply_system_settings(rotation: str, resolution: str, brightness: int, volume: int) -> None:
    """Apply the screen's brightness, the sound's volume and the screen's rotation and resolution."""
    logger.info(f"Applying system settings: rotation={rotation}, resolution={resolution}, brightness={brightness}%, volume={volume}%")
    await apply_brightness(brightness)
    await _apply_volume(volume)
    await _apply_x11_rotation_and_resolution(rotation, resolution)
    await _apply_wayland_rotation_and_resolution(rotation, resolution)


async def _apply_volume(volume: int) -> None:
    """PipeWire/PulseAudio's default output, or else the first ALSA control the sound card has."""
    if (await run_command("pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{volume}%"))[0] == 0:
        logger.info(f"Applied system volume {volume}% via pactl")
        return
    # Every card, not only the default: on a Pi that is HDMI (no controls) and the 3.5 mm jack is card 1.
    # -M: the hearing scale; on the raw one 20 % is -81 dB, silent.
    applied = False
    for card in sorted(path.removeprefix("/proc/asound/card") for path in glob.glob("/proc/asound/card[0-9]*")):
        for control in ALSA_VOLUME_CONTROLS:
            if (await run_command("amixer", "-M", "-c", card, "sset", control, f"{volume}%"))[0] == 0:
                logger.info(f"Applied system volume {volume}% via amixer card {card} control '{control}'")
                applied = True
                break
    if not applied:
        logger.debug("No sound tool took the volume")


def _mode_arguments(resolution: str) -> list[str]:
    """xrandr's and wlr-randr's resolution argument; none for "auto" (the screen's preferred mode)."""
    return ["--mode", resolution] if resolution and resolution != "auto" else []


async def _first_x11_screen() -> str | None:
    """The first connected output xrandr lists (e.g. HDMI-1), or None without X11."""
    exit_code, output, _ = await run_command("xrandr")
    screens = re.findall(r"(\S+)\s+connected", output) if exit_code == 0 else []
    return screens[0] if screens else None


async def _first_wayland_screen() -> str | None:
    """The first output wlr-randr lists (its lines that don't start with a space), or None without Wayland."""
    exit_code, output, _ = await run_command("wlr-randr")
    screens = re.findall(r"^(\S+)\s+", output, re.MULTILINE) if exit_code == 0 else []
    return screens[0] if screens else None


def _first_block(randr: str) -> str:
    """wlr-randr's lines for its first output."""
    return re.split(r"\n(?=\S)", randr.strip(), maxsplit=1)[0] if randr.strip() else ""


def _wayland_screen_is(block: str, rotation: str, resolution: str) -> bool:
    """Whether an output's wlr-randr lines already show the rotation and resolution ("auto": any mode)."""
    transform = re.search(r"^\s+Transform: (\S+)", block, re.MULTILINE)
    mode = re.search(r"^\s+(\d+x\d+) px,.*current", block, re.MULTILINE)
    return (bool(transform) and transform[1] == WAYLAND_TRANSFORM_FOR_ROTATION.get(rotation, "normal")
            and (not _mode_arguments(resolution) or (bool(mode) and mode[1] == resolution)))


async def _apply_x11_rotation_and_resolution(rotation: str, resolution: str) -> None:
    screen = await _first_x11_screen()
    if not screen:
        return
    await run_command("xrandr", "--output", screen, "--rotate", rotation, *_mode_arguments(resolution))
    logger.info(f"Applied xrandr display configuration for {screen}: rotate={rotation}, resolution={resolution}")


async def _configure_wayland_screen(screen: str, rotation: str, resolution: str) -> None:
    transform = WAYLAND_TRANSFORM_FOR_ROTATION.get(rotation, "normal")
    exit_code, _, error_output = await run_command(
        "wlr-randr", "--output", screen, "--transform", transform, *_mode_arguments(resolution))
    if exit_code != 0:
        logger.warning(f"wlr-randr couldn't set {screen} to transform={transform}, resolution={resolution}: {error_output.strip()}")
        return
    logger.info(f"Applied wlr-randr display configuration for {screen}: transform={transform}, resolution={resolution}")


async def _apply_wayland_rotation_and_resolution(rotation: str, resolution: str) -> None:
    for attempt in range(1, SECONDS_TO_WAIT_FOR_WAYLAND + 1):
        screen = await _first_wayland_screen()
        if screen:
            await _configure_wayland_screen(screen, rotation, resolution)
            return
        logger.debug(f"No Wayland screen yet, attempt {attempt}/{SECONDS_TO_WAIT_FOR_WAYLAND} (the compositor may still be starting)")
        if attempt < SECONDS_TO_WAIT_FOR_WAYLAND:
            await asyncio.sleep(1)


_restore_tries = 0  # how many times in a row restore_screen_settings tried to put the screen right
_page_misfit_seen = False  # the page had the wrong shape at the last look too: not only on its way to the right one


def _page_fits(block: str) -> bool:
    """Whether the page lies the way the lit screen does (upright or on its side), by the size it last told
    (js/kiosk/core.js). Only the direction: the page counts in CSS pixels. Yes when either isn't known."""
    mode = re.search(r"^\s+(\d+)x(\d+) px,.*current", block, re.MULTILINE)
    transform = re.search(r"^\s+Transform: (\S+)", block, re.MULTILINE)
    if not manager.page_size or not mode or not transform:
        return True
    width, height = int(mode[1]), int(mode[2])
    if transform[1].endswith(("90", "270")):
        width, height = height, width
    page_width, page_height = manager.page_size
    return (width > height) == (page_width > page_height)


async def restore_screen_settings() -> None:
    """Set the saved rotation and resolution again if the lit Wayland screen shows others. The compositor
    forgets them when the screen's connection comes and goes (a monitor waking up, its cable), and one that
    was off when the app started (a restart at night) didn't take them. Only when it differs: setting them
    again, and the screen off and on, makes it flicker (system_settings.py).

    The page's fullscreen window can keep the size of the wrong rotation (squeezed, cut off, 2026-12-21);
    the screen off and on again gives it the right one, as a reload doesn't. Off and on at once wasn't
    enough (2026-12-30), so it stays off a moment, longer each time, and the page's own size tells whether it worked."""
    global _restore_tries, _page_misfit_seen
    block = _first_block((await run_command("wlr-randr"))[1])
    if not re.search(r"^\s+Enabled: yes", block, re.MULTILINE):
        return
    system = load_config().get("system", {})
    rotation, resolution = system.get("rotation", "normal"), system.get("resolution", "auto")
    as_saved = _wayland_screen_is(block, rotation, resolution)
    if as_saved and _page_fits(block):
        _restore_tries, _page_misfit_seen = 0, False
        return
    if as_saved and not _page_misfit_seen:
        _page_misfit_seen = True  # it may just be turning: judged at the next look
        return
    if _restore_tries >= RESTORE_TRIES:
        return
    _restore_tries += 1
    _page_misfit_seen = False
    screen = block.split()[0]
    if as_saved:
        logger.warning(f"The page is {manager.page_size} and doesn't fill the turned screen: turning the screen off and on")
    else:
        logger.warning("The screen doesn't show the saved rotation or resolution: setting them again")
        await _configure_wayland_screen(screen, rotation, resolution)
    await _switch_wayland_screen(screen, "--off")
    await asyncio.sleep(SECONDS_OFF_TO_RESIZE * _restore_tries)
    await _switch_wayland_screen(screen, "--on")


async def _switch_wayland_screen(screen: str, switch: str) -> bool:
    exit_code, _, error_output = await run_command("wlr-randr", "--output", screen, switch)
    if exit_code != 0:
        logger.warning(f"wlr-randr couldn't set {screen} {switch}: {error_output.strip()}")
        return False
    logger.info(f"Set wlr-randr output {screen} to {switch}")
    return True


async def set_screen_power(on: bool) -> bool:
    """Turn the screen on or off with the first tool that works: wlr-randr (the mirror's Wayland),
    xset or xrandr (X11), or vcgencmd (a Pi's older firmware)."""
    global _restore_tries
    logger.info(f"Setting screen power state: {'on' if on else 'off'}")

    wayland_screen = await _first_wayland_screen()
    if wayland_screen:
        switch = "--on" if on else "--off"
        if not await _switch_wayland_screen(wayland_screen, switch):
            return False
        if on:
            _restore_tries = 0
            await restore_screen_settings()
        return True

    if (await run_command("xset", "dpms", "force", "on" if on else "off"))[0] == 0:
        logger.info(f"Turned screen {'on' if on else 'off'} via xset dpms")
        return True

    x11_screen = await _first_x11_screen()
    if x11_screen:
        switch = "--auto" if on else "--off"
        await run_command("xrandr", "--output", x11_screen, switch)
        logger.info(f"Set xrandr output {x11_screen} to {switch}")
        return True

    if (await run_command("vcgencmd", "display_power", "1" if on else "0"))[0] == 0:
        logger.info(f"Set Raspberry Pi screen power to {'on' if on else 'off'} via vcgencmd")
        return True
    return False
