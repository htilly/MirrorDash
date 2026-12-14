# SPDX-License-Identifier: AGPL-3.0-only
"""The camera (ARCHITECTURE #71): the core's side of mirrordash-camera.service.

The service (camera/mirrordash_camera.py in the repo, /opt/mirrordash-camera on a mirror) is the one process that
opens the camera; the core only hears what it saw, one JSON line at a time, over its Unix socket. This file starts
and stops the service, keeps the connection, and passes on what it hears:
  motion   becomes the presence sensor "camera" (gpio_inputs.presence): hardware.motion, the screen's wake
  person   hardware.person {"person": name | "unknown" | None} on every change, for modules and Home Assistant
camera_link is the one running copy. /etc is a RAM overlay, so the core starts the service at every start
instead of `systemctl enable` (as Matter, features/matter)."""

import asyncio
import json
import logging

from mirrordash_core.config import load_config, save_config
from mirrordash_core.event_bus import event_bus
from mirrordash_core.features.hardware.inputs import gpio_inputs
from mirrordash_core.host import run_command

logger = logging.getLogger("mirrordash.core.camera")

SOCKET_PATH = "/run/mirrordash-camera/camera.sock"
UNIT = "mirrordash-camera"
RECONNECT = 5.0  # s between tries while the service is starting or gone
ENROLL_TIMEOUT = 30.0  # s; the service gives up after 20


def camera_enabled(config: dict | None = None) -> bool:
    camera = (config if config is not None else load_config()).get("camera")
    return isinstance(camera, dict) and camera.get("enabled") is True


class CameraLink:
    def __init__(self, socket_path: str = SOCKET_PATH):
        self.socket_path = socket_path
        self.task: asyncio.Task | None = None
        self.writer: asyncio.StreamWriter | None = None
        self.camera_found: bool | None = None  # None until the service said
        self.faces_available: bool | None = None
        self.person: str | None = None
        self.people: list[str] = []
        self._enrolling: asyncio.Future | None = None

    async def start(self) -> None:
        """At the app's start: the service and the connection, if the owner turned the camera on."""
        if camera_enabled():
            await self.turn_on(save=False)

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        self._lost()

    async def turn_on(self, save: bool = True) -> bool:
        if save:
            config = load_config()
            config["camera"] = {"enabled": True}
            save_config(config)
        ok = await systemctl("start")
        if not self.task:
            self.task = asyncio.create_task(self._connect())
        return ok

    async def turn_off(self) -> None:
        config = load_config()
        config["camera"] = {"enabled": False}
        save_config(config)
        await self.stop()
        await systemctl("stop")
        self.camera_found = self.faces_available = None

    async def enroll(self, name: str) -> str | None:
        """Add the person standing in front of the mirror: None when done, else why not."""
        if not self.writer:
            return "The camera isn't running."
        if self._enrolling and not self._enrolling.done():
            return "Someone is already being added."
        self._enrolling = asyncio.get_running_loop().create_future()
        await self._send(enroll=name)
        try:
            return await asyncio.wait_for(self._enrolling, ENROLL_TIMEOUT)
        except TimeoutError:
            return "The camera didn't answer."

    async def forget(self, name: str) -> None:
        await self._send(forget=name)

    async def pause(self, paused: bool) -> None:
        """Privacy mode: the camera off while it's on."""
        await self._send(pause=paused)

    async def _send(self, **message) -> None:
        if self.writer:
            self.writer.write((json.dumps(message) + "\n").encode())
            await self.writer.drain()

    async def _connect(self) -> None:
        while True:
            try:
                reader, self.writer = await asyncio.open_unix_connection(self.socket_path, limit=65536)
                logger.info("Connected to the camera")
                # Privacy mode, as power/privacy.py privacy_on reads it: power tells the camera of each change
                # (set_privacy), so importing it here would make the two features import each other
                privacy = load_config().get("privacy")
                await self._send(pause=isinstance(privacy, dict) and privacy.get("on") is True)
                while line := await reader.readline():
                    self.on_message(json.loads(line))
            except (OSError, ValueError) as e:
                logger.debug(f"Camera connection: {e!r}")
            finally:
                if self.writer:
                    self.writer.close()
                self._lost()
            await asyncio.sleep(RECONNECT)

    def _lost(self) -> None:
        """The connection is gone: what it said no longer holds."""
        self.writer = None
        self.on_message({"motion": False, "person": None})
        if self._enrolling and not self._enrolling.done():
            self._enrolling.set_result("The camera stopped.")

    def on_message(self, message: dict) -> None:
        if not isinstance(message, dict):
            return
        if isinstance(message.get("camera"), bool):
            self.camera_found = message["camera"]
        if isinstance(message.get("faces"), bool):
            self.faces_available = message["faces"]
        if isinstance(message.get("people"), list):
            self.people = [name for name in message["people"] if isinstance(name, str)]
        if isinstance(message.get("motion"), bool) and gpio_inputs.presence.get("camera", False) != message["motion"]:
            gpio_inputs.set_presence("camera", message["motion"])
        if "person" in message and (message["person"] is None or isinstance(message["person"], str)) \
                and message["person"] != self.person:
            self.person = message["person"]
            event_bus.publish("hardware.person", {"person": self.person})
        if self._enrolling and not self._enrolling.done():
            if isinstance(message.get("enrolled"), str):
                self._enrolling.set_result(None)
            elif isinstance(message.get("enroll_error"), str):
                self._enrolling.set_result(message["enroll_error"])


async def systemctl(action: str) -> bool:
    """`sudo systemctl <action> mirrordash-camera`: whether it worked."""
    exit_code, _, error_output = await run_command("sudo", "-n", "systemctl", action, UNIT, timeout=30)
    if exit_code != 0:
        logger.error(f"systemctl {action} {UNIT} failed: {error_output.strip()}")
    return exit_code == 0


camera_link = CameraLink()
