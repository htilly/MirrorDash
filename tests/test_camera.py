# SPDX-License-Identifier: AGPL-3.0-only
"""The camera (ARCHITECTURE #71): the service's logic without a camera or OpenCV, and the core's side of it."""

import asyncio
import importlib.util
import json
import os
import tempfile
from pathlib import Path

from mirrordash_core.event_bus import event_bus
from mirrordash_core.features.camera.link import CameraLink
from mirrordash_core.features.hardware.devices import has_presence_sensor
from mirrordash_core.features.hardware.inputs import gpio_inputs

spec = importlib.util.spec_from_file_location("mirrordash_camera", Path(__file__).parent.parent / "camera" / "mirrordash_camera.py")
cam = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cam)


def frame(brightness: int, box: tuple[int, int] | None = None) -> bytes:
    """A frame of one brightness, with an optional white square (x, y) of 80x80 pixels."""
    y = bytearray([brightness]) * (cam.WIDTH * cam.HEIGHT)
    if box:
        for row in range(box[1], box[1] + 80):
            y[row * cam.WIDTH + box[0]:row * cam.WIDTH + box[0] + 80] = b"\xff" * 80
    return bytes(y) + bytes(cam.FRAME_SIZE - len(y))


def test_motion_starts_on_a_change_and_ends_after_the_hold():
    motion = cam.MotionDetector()
    grid = cam.frame_luma_grid
    assert len(grid(frame(50))) == 40 * 30
    assert motion.feed(grid(frame(50)), 0.0) is None  # the first frame has nothing to compare with
    assert motion.feed(grid(frame(52)), 0.2) is None  # noise: no pixel moved enough
    assert motion.feed(grid(frame(50, box=(100, 80))), 0.4) is True
    assert motion.feed(grid(frame(50, box=(100, 80))), 10.0) is None  # still, but within the hold
    assert motion.seen(20.0) is None  # a face keeps it on
    assert motion.feed(grid(frame(50, box=(100, 80))), 20.0 + cam.MotionDetector.MOTION_HOLD) is False


def test_best_match_needs_the_threshold():
    people = {"Ann": cam.normalized([1.0, 0.0, 0.0]), "Bo": cam.normalized([0.0, 1.0, 0.0])}
    assert cam.best_match(cam.normalized([0.9, 0.1, 0.0]), people) == "Ann"
    assert cam.best_match(cam.normalized([0.1, 0.9, 0.2]), people) == "Bo"
    assert cam.best_match(cam.normalized([0.0, 0.0, 1.0]), people) == "unknown"
    assert cam.best_match([1.0, 0.0, 0.0], {}) == "unknown"


def test_person_is_held_and_a_known_name_wins():
    tracker = cam.PersonTracker()
    assert tracker.update(["unknown"], 0.0) == (True, "unknown")
    assert tracker.update(["Ann", "unknown"], 1.0) == (True, "Ann")
    assert tracker.update([], 5.0) == (False, "Ann")  # a turned head doesn't flicker
    assert tracker.update([], 1.0 + cam.PersonTracker.PERSON_HOLD) == (True, None)


def test_enrollment_averages_one_face_and_explains_a_failure():
    enrollment = cam.Enrollment("Ann", 0.0)
    for _ in range(cam.Enrollment.SAMPLES - 1):
        assert enrollment.add([[1.0, 0.0]]) is None
    assert enrollment.add([[0.0, 1.0], [1.0, 0.0]]) is None  # two faces: not a sample
    assert enrollment.add([[1.0, 0.0]]) == [1.0, 0.0]
    crowded = cam.Enrollment("Bo", 0.0)
    crowded.add([[1.0], [1.0]])
    assert crowded.failed(1.0) is None
    assert "More than one face" in crowded.failed(cam.Enrollment.TIMEOUT)
    assert "No face" in cam.Enrollment("Cy", 0.0).failed(cam.Enrollment.TIMEOUT)


def test_names():
    assert cam.check_name("  Ann   Berg ") == "Ann Berg"
    for bad in ("", "   ", "x" * (cam.NAME_MAX + 1), "Unknown", "none", "a\x07b", None, 3):
        assert cam.check_name(bad) is None


def test_face_store_keeps_only_good_entries(tmp_path):
    path = tmp_path / "faces.json"
    path.write_text(json.dumps({"people": {"Ann": [1, 0], "unknown": [1], "Bo": "x"}}))
    store = cam.FaceStore(path)
    assert store.people == {"Ann": [1.0, 0.0]}
    store.people["Bo"] = [0.0, 1.0]
    store.save()
    assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    assert cam.FaceStore(path).people == {"Ann": [1.0, 0.0], "Bo": [0.0, 1.0]}
    path.write_text("not json")
    assert cam.FaceStore(path).people == {}


def test_presence_sensor_includes_the_camera():
    assert not has_presence_sensor({})
    assert has_presence_sensor({"system": {"devices": [{"type": "pir", "pin": 4}]}})
    assert has_presence_sensor({"camera": {"enabled": True}})
    assert not has_presence_sensor({"camera": {"enabled": False}})


def test_link_turns_messages_into_presence_and_person_events():
    link, seen = CameraLink(), []
    event_bus.subscribe("hardware.motion", seen.append)
    event_bus.subscribe("hardware.person", seen.append)
    try:
        link.on_message({"camera": True, "faces": True, "people": ["Ann", 3]})
        assert (link.camera_found, link.faces_available, link.people) == (True, True, ["Ann"])
        link.on_message({"motion": True, "person": "Ann"})
        assert gpio_inputs.presence["camera"] and gpio_inputs.motion_active
        link.on_message({"person": "Ann"})  # no change, no event
        link.on_message({"motion": False, "person": None})
        link.on_message({"person": ["not", "a", "name"]})  # ignored
        assert seen == [{"motion": True, "sensor": "camera"}, {"person": "Ann"},
                        {"motion": False, "sensor": "camera"}, {"person": None}]
    finally:
        event_bus.unsubscribe("hardware.motion", seen.append)
        event_bus.unsubscribe("hardware.person", seen.append)
        gpio_inputs.presence.pop("camera", None)


def test_link_talks_to_the_service_over_its_socket():
    """enroll() waits for the service's answer; a lost connection clears presence and the person."""
    folder = tempfile.TemporaryDirectory()  # pytest's tmp_path is longer than a socket path may be on macOS
    socket_path = os.path.join(folder.name, "camera.sock")

    async def run():
        received = []

        async def service(reader, writer):
            writer.write(b'{"camera": true, "motion": true, "person": "Ann"}\n')
            while line := await reader.readline():
                message = json.loads(line)
                received.append(message)
                if "enroll" in message:
                    writer.write(json.dumps({"enrolled": message["enroll"], "people": ["Ann", "Bo"]}).encode() + b"\n")
                    await writer.drain()
                    writer.close()  # then the service goes away

        server = await asyncio.start_unix_server(service, socket_path)
        link = CameraLink(socket_path)
        link.task = asyncio.create_task(link._connect())
        for _ in range(50):
            if link.person == "Ann":
                break
            await asyncio.sleep(0.02)
        assert link.camera_found and gpio_inputs.presence.get("camera")
        assert await link.enroll("Bo") is None
        assert link.people == ["Ann", "Bo"]
        for _ in range(50):
            if link.writer is None:
                break
            await asyncio.sleep(0.02)
        assert link.person is None and not gpio_inputs.presence.get("camera")
        assert await link.enroll("Cy") == "The camera isn't running."
        assert received[0] == {"pause": False}
        await link.stop()
        server.close()

    try:
        asyncio.run(run())
    finally:
        gpio_inputs.presence.pop("camera", None)
        folder.cleanup()
