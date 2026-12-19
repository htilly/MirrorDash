# SPDX-License-Identifier: AGPL-3.0-only
"""The mirror's camera (ARCHITECTURE #71): motion and who stands in front of the mirror, never a picture.

Runs as its own user (mirrordash-camera, the one user that may open the camera), from mirrordash-camera.service,
which the core starts when Hardware > Camera is on. It reads small frames from `rpicam-vid` (libcamera does the
sensor and the Pi's ISP), compares each with the one before for motion, and while someone is there looks for faces
with OpenCV (YuNet finds them, SFace turns one into 128 numbers) and compares those with the people the owner added.
Pictures stay in this process's memory, a frame at a time; the faces file holds those numbers per name.

The core (user pi, nobody else: SO_PEERCRED) talks to it over a Unix socket, one JSON object per line.
  To the core:   {"camera": bool}   whether rpicam-vid gives frames      {"faces": bool}  whether OpenCV loaded
                 {"motion": bool}   someone moved within MOTION_HOLD s    {"person": name | "unknown" | null}
                 {"people": [names]}                                      {"enrolled": name} | {"enroll_error": text}
  From the core: {"pause": bool} (privacy mode: the camera off)  {"enroll": name}  {"forget": name}

The logic (MotionDetector, best_match, PersonTracker, Enrollment) is plain Python, tested without a camera
(tests/test_camera.py); only Faces needs OpenCV and numpy, from this service's own venv in the OS image."""

import json
import logging
import math
import os
import pwd
import selectors
import signal
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

logger = logging.getLogger("mirrordash-camera")

# 320 is a multiple of 64: rpicam-vid's yuv420 rows then have no padding, so a frame is exactly WIDTH*HEIGHT*3/2 bytes
WIDTH, HEIGHT, FPS = 320, 240, 5
FRAME_SIZE = WIDTH * HEIGHT * 3 // 2
SOCKET_PATH = os.environ.get("CAMERA_SOCKET", "/run/mirrordash-camera/camera.sock")
DATA_DIR = Path(os.environ.get("CAMERA_DATA", "/storage/mirrordash/camera"))
MODEL_DIR = Path(os.environ.get("CAMERA_MODELS", "/opt/mirrordash-camera/models"))
CORE_USER = "pi"
RETRY_CAMERA = 30.0  # s between tries while rpicam-vid gives nothing (no camera, cable out)
FACE_INTERVAL = 0.5  # s between face searches while someone is there: about 0.2 s of a Pi 4 core each
NAME_MAX = 40
RESERVED_NAMES = {"unknown", "none"}  # the person sensor's own states


def frame_luma_grid(frame: bytes, step: int = 8) -> bytes:
    """Every step-th pixel of every step-th row of the frame's Y (brightness) plane: 40x30 at 320x240."""
    return b"".join(frame[row * WIDTH:(row + 1) * WIDTH:step] for row in range(0, HEIGHT, step))


class MotionDetector:
    """Motion from frame to frame: a frame moved when more than AREA of its grid's pixels changed by more than
    PIXEL_DELTA; someone is there from that frame until MOTION_HOLD s pass without one (or a face, seen()).
    ponytail: plain frame differencing on 1200 pixels. A lamp switched on reads as motion once (one hold); auto
    exposure adapts slowly enough to pass. A background model (cv2.createBackgroundSubtractorMOG2) is the upgrade
    if shadows or curtains wake the mirror."""

    PIXEL_DELTA = 25
    AREA = 0.02
    MOTION_HOLD = 30.0

    def __init__(self):
        self.previous: bytes | None = None
        self.last_motion = -math.inf
        self.active = False

    def feed(self, grid: bytes, now: float) -> bool | None:
        """The new state when it changed with this frame, else None."""
        if self.previous is not None and len(self.previous) == len(grid):
            changed = sum(1 for a, b in zip(grid, self.previous, strict=True) if abs(a - b) > self.PIXEL_DELTA)
            if changed > self.AREA * len(grid):
                self.last_motion = now
        self.previous = grid
        return self._update(now)

    def seen(self, now: float) -> bool | None:
        """A face counts as someone there: a person standing still keeps the mirror awake."""
        self.last_motion = now
        return self._update(now)

    def _update(self, now: float) -> bool | None:
        active = now - self.last_motion < self.MOTION_HOLD
        if active != self.active:
            self.active = active
            return active
        return None


def normalized(vector: list[float]) -> list[float]:
    length = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / length for value in vector]


def best_match(feature: list[float], people: dict[str, list[float]], threshold: float = 0.363) -> str:
    """The name whose face is nearest (cosine similarity of normalized features), or "unknown" below threshold.
    0.363 is the cosine threshold SFace's authors give (OpenCV's face_recognition_sface sample)."""
    best_name, best_score = "unknown", threshold
    for name, known in people.items():
        score = sum(a * b for a, b in zip(feature, known, strict=False))  # a stored face of another length scores low
        if score >= best_score:
            best_name, best_score = name, score
    return best_name


class PersonTracker:
    """Who is in front of the mirror: a name (or "unknown") for PERSON_HOLD s after the face was last seen, so a
    turned head doesn't flicker the state. A known name wins over "unknown" while both are held."""

    PERSON_HOLD = 10.0

    def __init__(self):
        self.person: str | None = None
        self.last_seen: dict[str, float] = {}

    def update(self, names: list[str], now: float) -> tuple[bool, str | None]:
        """(whether the person changed, who it is now) after a face search that found these names."""
        for name in names:
            self.last_seen[name] = now
        self.last_seen = {name: at for name, at in self.last_seen.items() if now - at < self.PERSON_HOLD}
        known = sorted((at, name) for name, at in self.last_seen.items() if name != "unknown")
        person = known[-1][1] if known else ("unknown" if self.last_seen else None)
        changed, self.person = person != self.person, person
        return changed, person


class Enrollment:
    """Adding a person: SAMPLES frames with exactly one face, averaged, within TIMEOUT s."""

    SAMPLES = 5
    TIMEOUT = 20.0

    def __init__(self, name: str, now: float):
        self.name, self.started = name, now
        self.features: list[list[float]] = []
        self.crowded = False

    def add(self, features: list[list[float]]) -> list[float] | None:
        """The person's face once there are enough samples, else None."""
        if len(features) > 1:
            self.crowded = True
        elif features:
            self.features.append(features[0])
        if len(self.features) < self.SAMPLES:
            return None
        return normalized([sum(column) / len(self.features) for column in zip(*self.features, strict=True)])

    def failed(self, now: float) -> str | None:
        if now - self.started < self.TIMEOUT:
            return None
        if self.crowded and not self.features:
            return "More than one face was seen. Only the person to add should stand in front of the mirror."
        return "No face was seen. Stand in front of the mirror, facing it, in good light, and try again."


def check_name(name) -> str | None:
    """The name cleaned up, or None if it can't be one."""
    if not isinstance(name, str):
        return None
    name = " ".join(name.split())
    if not 0 < len(name) <= NAME_MAX or not name.isprintable() or name.lower() in RESERVED_NAMES:
        return None
    return name


class FaceStore:
    """The owner's people, {name: feature}, in DATA_DIR/faces.json (0600, this service's user's alone)."""

    def __init__(self, path: Path):
        self.path = path
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.people = {name: [float(v) for v in feature] for name, feature in data.get("people", {}).items()
                           if check_name(name) == name and isinstance(feature, list)}
        except (OSError, ValueError, AttributeError, TypeError):
            self.people = {}

    def save(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        file_descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as f:
            json.dump({"people": self.people}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, self.path)


class Faces:
    """OpenCV's YuNet (find faces) and SFace (a face as 128 numbers). Needs cv2 and numpy."""

    def __init__(self, model_dir: Path):
        import cv2
        import numpy
        self.cv2, self.numpy = cv2, numpy
        self.detector = cv2.FaceDetectorYN.create(str(model_dir / "face_detection_yunet_2023mar.onnx"), "",
                                                  (WIDTH, HEIGHT), 0.8)
        self.recognizer = cv2.FaceRecognizerSF.create(str(model_dir / "face_recognition_sface_2021dec.onnx"), "")
        cv2.setNumThreads(1)  # one core of four: the screen and the modules keep the rest

    def features(self, frame: bytes) -> list[list[float]]:
        """A feature per face in the frame (I420), the largest first."""
        image = self.cv2.cvtColor(self.numpy.frombuffer(frame, self.numpy.uint8).reshape(HEIGHT * 3 // 2, WIDTH),
                                  self.cv2.COLOR_YUV2BGR_I420)
        _, faces = self.detector.detect(image)
        if faces is None:
            return []
        faces = sorted(faces, key=lambda face: face[2] * face[3], reverse=True)
        return [normalized(self.recognizer.feature(self.recognizer.alignCrop(image, face)).flatten().tolist())
                for face in faces]


class Camera:
    """The service: the camera process, the core's socket, and the state between them."""

    def __init__(self):
        self.selector = selectors.DefaultSelector()
        self.store = FaceStore(DATA_DIR / "faces.json")
        self.motion, self.tracker = MotionDetector(), PersonTracker()
        self.enrollment: Enrollment | None = None
        self.process: subprocess.Popen | None = None
        self.buffer = bytearray()
        self.camera_ok = False
        self.paused = False
        self.next_try = 0.0
        self.last_face_search = -math.inf
        self.client: socket.socket | None = None
        self.client_buffer = bytearray()
        try:
            self.faces: Faces | None = Faces(MODEL_DIR)
        except Exception as e:  # no OpenCV or no models: motion still works
            logger.error(f"Face recognition is off: {e}")
            self.faces = None
        self.core_uid = pwd.getpwnam(CORE_USER).pw_uid

    # The core's socket

    def listen(self) -> None:
        Path(SOCKET_PATH).unlink(missing_ok=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(SOCKET_PATH)
        os.chmod(SOCKET_PATH, 0o666)  # anyone may connect; only pi is answered (accept)
        server.listen(2)
        self.selector.register(server, selectors.EVENT_READ, self.accept)

    def accept(self, server: socket.socket) -> None:
        connection, _ = server.accept()
        _, uid, _ = struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        if uid != self.core_uid:
            logger.warning(f"Refused a connection from uid {uid}")
            connection.close()
            return
        if self.client:  # the core reconnected: the old connection is gone
            self.drop_client()
        self.client, self.client_buffer = connection, bytearray()
        self.selector.register(connection, selectors.EVENT_READ, self.read_client)
        self.send(camera=self.camera_ok, faces=self.faces is not None, motion=self.motion.active,
                  person=self.tracker.person, people=sorted(self.store.people))

    def drop_client(self) -> None:
        self.selector.unregister(self.client)
        self.client.close()
        self.client = None

    def send(self, **message) -> None:
        if self.client:
            try:
                self.client.sendall((json.dumps(message) + "\n").encode())
            except OSError:
                self.drop_client()

    def read_client(self, connection: socket.socket) -> None:
        data = connection.recv(4096)
        if not data:
            self.drop_client()
            return
        self.client_buffer += data
        if len(self.client_buffer) > 65536:  # no line is this long: not the core speaking
            self.drop_client()
            return
        while b"\n" in self.client_buffer:
            line, _, rest = self.client_buffer.partition(b"\n")
            self.client_buffer = bytearray(rest)
            try:
                self.command(json.loads(line))
            except (ValueError, AttributeError) as e:
                logger.warning(f"Unreadable command: {e}")

    def command(self, message: dict) -> None:
        if "pause" in message:
            self.paused = message["pause"] is True
            if self.paused:
                self.stop_camera()
            else:
                self.next_try = 0.0
        if "enroll" in message:
            if not (name := check_name(message["enroll"])):
                self.send(enroll_error=f"Give a name of 1 to {NAME_MAX} characters, not “unknown” or “none”.")
            elif not self.faces:
                self.send(enroll_error="Face recognition isn't available on this mirror.")
            elif not self.process:
                self.send(enroll_error="The camera isn't running.")
            else:
                self.enrollment = Enrollment(name, time.monotonic())
        if "forget" in message and message["forget"] in self.store.people:
            del self.store.people[message["forget"]]
            self.store.save()
            self.send(people=sorted(self.store.people))

    # The camera

    def start_camera(self) -> None:
        self.next_try = time.monotonic() + RETRY_CAMERA
        command = ["rpicam-vid", "-t", "0", "-n", "--codec", "yuv420", "--width", str(WIDTH), "--height", str(HEIGHT),
                   "--framerate", str(FPS), "--flush", "-o", "-"]
        try:
            self.process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                            env={**os.environ, "LIBCAMERA_LOG_LEVELS": "*:ERROR"})
        except OSError as e:
            logger.error(f"Can't start rpicam-vid: {e}")
            return
        os.set_blocking(self.process.stdout.fileno(), False)
        self.selector.register(self.process.stdout, selectors.EVENT_READ, self.read_camera)
        self.buffer = bytearray()

    def stop_camera(self) -> None:
        if self.process:
            self.selector.unregister(self.process.stdout)
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
            self.process.stdout.close()
            self.process = None
        if self.camera_ok:
            self.camera_ok = False
            self.send(camera=False)
        now = time.monotonic()
        self.motion.last_motion = -math.inf
        if self.motion._update(now) is not None:
            self.send(motion=False)
        self.tracker.last_seen.clear()
        if self.tracker.update([], now)[0]:
            self.send(person=None)

    def read_camera(self, pipe) -> None:
        try:
            data = os.read(pipe.fileno(), FRAME_SIZE * 2)
        except BlockingIOError:
            return
        if not data:  # rpicam-vid ended: no camera, or it failed
            logger.warning("rpicam-vid stopped. Is a camera connected to the camera connector?")
            self.stop_camera()
            return
        self.buffer += data
        while len(self.buffer) >= FRAME_SIZE:
            frame, self.buffer = bytes(self.buffer[:FRAME_SIZE]), self.buffer[FRAME_SIZE:]
            if not self.camera_ok:
                self.camera_ok = True
                self.send(camera=True)
            self.on_frame(frame, time.monotonic())

    def on_frame(self, frame: bytes, now: float) -> None:
        if (change := self.motion.feed(frame_luma_grid(frame), now)) is not None:
            self.send(motion=change)
        searching = self.faces and (self.motion.active or self.enrollment)
        if not searching or now - self.last_face_search < FACE_INTERVAL:
            self.tick(now)
            return
        self.last_face_search = now
        features = self.faces.features(frame)
        if self.enrollment and (face := self.enrollment.add(features)):
            self.store.people[self.enrollment.name] = face
            self.store.save()
            self.send(enrolled=self.enrollment.name, people=sorted(self.store.people))
            self.enrollment = None
        names = [best_match(feature, self.store.people) for feature in features]
        if names and (change := self.motion.seen(now)) is not None:
            self.send(motion=change)
        changed, person = self.tracker.update(names, now)
        if changed:
            self.send(person=person)
        self.tick(now)

    def tick(self, now: float) -> None:
        """What changes with time alone: the holds running out, an enrollment that took too long."""
        if (change := self.motion._update(now)) is not None:
            self.send(motion=change)
        changed, person = self.tracker.update([], now)
        if changed:
            self.send(person=person)
        if self.enrollment and (error := self.enrollment.failed(now)):
            self.send(enroll_error=error)
            self.enrollment = None

    def run(self) -> None:
        self.listen()
        while True:
            now = time.monotonic()
            if not self.process and not self.paused and now >= self.next_try:
                self.start_camera()
            for key, _ in self.selector.select(timeout=1.0):
                key.data(key.fileobj)
            if not self.process:
                self.tick(time.monotonic())


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    camera = Camera()
    try:
        camera.run()
    finally:
        camera.stop_camera()


if __name__ == "__main__":
    main()
