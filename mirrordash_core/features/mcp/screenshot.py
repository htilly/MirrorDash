# SPDX-License-Identifier: AGPL-3.0-only
"""A picture of the mirror's screen, for the MCP tool get_screenshot (fork only, FORK.md).

The screen is labwc's (Wayland), which offers wlr-screencopy: the same protocol grim uses. grim isn't in
the OS image, and the OS is upstream's, so this is a small client of that protocol in plain Python: it
asks the compositor to copy its first output into shared memory, turns the output's rotation back so the
picture is the screen as people see it, and encodes a PNG. Python's standard library only."""

import array
import mmap
import os
import socket
import struct
import zlib

TIMEOUT = 5.0
DISPLAY, REGISTRY, SYNC, SHM, OUTPUT, MANAGER, FRAME, POOL, BUFFER, SYNC2 = range(1, 11)
# wl_shm formats whose bytes, in memory, are B G R x (0, 1) or R G B x (the fourccs)
BGRX = {0, 1}
RGBX = {0x34324258, 0x34324241}  # XBGR8888, ABGR8888


class ScreenshotError(RuntimeError):
    pass


def _string(text: str) -> bytes:
    raw = text.encode() + b"\0"
    return struct.pack("<I", len(raw)) + raw + b"\0" * (-len(raw) % 4)


def _message(object_id: int, opcode: int, body: bytes = b"") -> bytes:
    return struct.pack("<II", object_id, (8 + len(body)) << 16 | opcode) + body


def _read_string(body: bytes, at: int) -> tuple[str, int]:
    length = struct.unpack_from("<I", body, at)[0]
    text = body[at + 4:at + 4 + length - 1].decode(errors="replace")
    return text, at + 4 + length + (-length % 4)


class _Connection:
    def __init__(self, path: str):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(TIMEOUT)
        self.sock.connect(path)
        self.pending = b""

    def send(self, data: bytes, fd: int | None = None):
        if fd is None:
            self.sock.sendall(data)
        else:
            socket.send_fds(self.sock, [data], [fd])

    def events(self):
        """(object id, opcode, body), one at a time, as the compositor sends them."""
        while True:
            while len(self.pending) >= 8:
                object_id, word = struct.unpack_from("<II", self.pending)
                size = word >> 16
                if size < 8 or len(self.pending) < size:
                    break
                body, self.pending = self.pending[8:size], self.pending[size:]
                if object_id == DISPLAY and word & 0xFFFF == 0:  # wl_display.error
                    _, code = struct.unpack_from("<II", body)
                    raise ScreenshotError(f"The compositor refused: {_read_string(body, 8)[0]} ({code})")
                yield object_id, word & 0xFFFF, body
            try:
                chunk = self.sock.recv(65536)
            except TimeoutError as e:
                raise ScreenshotError("The screen didn't answer in time.") from e
            if not chunk:
                raise ScreenshotError("The compositor closed the connection.")
            self.pending += chunk

    def close(self):
        self.sock.close()


def capture(path: str | None = None) -> tuple[bytes, int, int, int, int, bool, int]:
    """(pixels, width, height, stride, shm format, y inverted, the output's transform) of the first screen."""
    if path is None:
        runtime, display = os.environ.get("XDG_RUNTIME_DIR"), os.environ.get("WAYLAND_DISPLAY")
        if not runtime or not display:
            raise ScreenshotError("No screen here: this isn't the mirror (no Wayland display).")
        path = os.path.join(runtime, display)
    try:
        connection = _Connection(path)
    except OSError as e:
        raise ScreenshotError(f"The screen isn't running ({e.strerror or e}).") from e
    try:
        return _capture(connection)
    finally:
        connection.close()


def _capture(c: _Connection):
    c.send(_message(DISPLAY, 1, struct.pack("<I", REGISTRY)) + _message(DISPLAY, 0, struct.pack("<I", SYNC)))
    globals_ = {}
    for object_id, opcode, body in c.events():
        if object_id == REGISTRY and opcode == 0:
            name = struct.unpack_from("<I", body)[0]
            interface, at = _read_string(body, 4)
            globals_.setdefault(interface, (name, struct.unpack_from("<I", body, at)[0]))
        elif object_id == SYNC and opcode == 0:
            break
    if "zwlr_screencopy_manager_v1" not in globals_:
        raise ScreenshotError("The compositor doesn't offer screen copies (wlr-screencopy).")
    if "wl_output" not in globals_ or "wl_shm" not in globals_:
        raise ScreenshotError("No screen is connected.")

    def bind(interface: str, new_id: int, most: int) -> bytes:
        name, version = globals_[interface]
        return _message(REGISTRY, 0, struct.pack("<I", name) + _string(interface)
                        + struct.pack("<II", min(version, most), new_id))

    manager_version = min(globals_["zwlr_screencopy_manager_v1"][1], 3)
    c.send(bind("wl_shm", SHM, 1) + bind("wl_output", OUTPUT, 3) + bind("zwlr_screencopy_manager_v1", MANAGER, 3)
           + _message(MANAGER, 0, struct.pack("<IiI", FRAME, 0, OUTPUT)))  # capture_output, no cursor

    transform, shm_buffer, y_invert = 0, None, False
    for object_id, opcode, body in c.events():
        if object_id == OUTPUT and opcode == 0:  # geometry: x y w h subpixel make model transform
            _, at = _read_string(body, 20)
            _, at = _read_string(body, at)
            transform = struct.unpack_from("<i", body, at)[0]
        elif object_id == FRAME and opcode == 0:  # buffer: format width height stride
            shm_buffer = struct.unpack_from("<IIII", body)
            if manager_version < 3:
                break
        elif object_id == FRAME and opcode == 6:  # buffer_done
            break
        elif object_id == FRAME and opcode == 3:
            raise ScreenshotError("The compositor couldn't copy the screen.")
    if shm_buffer is None:
        raise ScreenshotError("The compositor offered no buffer the mirror can read.")
    shm_format, width, height, stride = shm_buffer
    if shm_format not in BGRX | RGBX:
        raise ScreenshotError(f"The screen's pixel format ({shm_format:#x}) isn't one this reads.")

    size = stride * height
    fd = os.memfd_create("mirrordash-screenshot")
    try:
        os.ftruncate(fd, size)
        c.send(_message(SHM, 0, struct.pack("<Ii", POOL, size)), fd=fd)
        c.send(_message(POOL, 0, struct.pack("<IiiiiI", BUFFER, 0, width, height, stride, shm_format))
               + _message(FRAME, 0, struct.pack("<I", BUFFER)))
        for object_id, opcode, body in c.events():
            if object_id == FRAME and opcode == 1:
                y_invert = bool(struct.unpack_from("<I", body)[0] & 1)
            elif object_id == FRAME and opcode == 2:
                break
            elif object_id == FRAME and opcode == 3:
                raise ScreenshotError("The compositor couldn't copy the screen.")
        with mmap.mmap(fd, size, prot=mmap.PROT_READ) as pixels:
            return bytes(pixels), width, height, stride, shm_format, y_invert, transform
    finally:
        os.close(fd)


def _rotate(words: array.array, width: int, height: int, clockwise: bool) -> array.array:
    turned = array.array("I")
    for r in range(width):
        column = words[r::width] if clockwise else words[width - 1 - r::width]
        turned.extend(column[::-1] if clockwise else column)
    return turned


def _mirror(words: array.array, width: int, height: int) -> array.array:
    flipped = array.array("I")
    for row in range(height):
        flipped.extend(words[row * width:(row + 1) * width][::-1])
    return flipped


def as_seen(pixels: bytes, width: int, height: int, stride: int, y_invert: bool, transform: int,
            step: int = 1) -> tuple[array.array, int, int]:
    """The pixels as 32-bit words, every step-th one, turned the way people see the screen.

    The copy is in the output's own orientation: the compositor turned the picture by the output's
    transform (wl_output: 90 is a quarter turn counter-clockwise, 4-7 also mirrored), so this undoes it."""
    words = array.array("I")
    rows = range(height - 1, -1, -step) if y_invert else range(0, height, step)  # y_invert: bottom row first
    for row in rows:
        line = array.array("I", pixels[row * stride:row * stride + width * 4])
        words.extend(line[::step])
    width, height = len(range(0, width, step)), len(rows)
    turns = transform & 3
    if turns == 1:
        words, width, height = _rotate(words, width, height, clockwise=True), height, width
    elif turns == 2:
        words = words[::-1]
    elif turns == 3:
        words, width, height = _rotate(words, width, height, clockwise=False), height, width
    if transform & 4:
        words = _mirror(words, width, height)
    return words, width, height


def png(words: array.array, width: int, height: int, shm_format: int) -> bytes:
    raw = words.tobytes()
    rgb = bytearray(width * height * 3)
    first, last = (2, 0) if shm_format in BGRX else (0, 2)
    rgb[0::3], rgb[1::3], rgb[2::3] = raw[first::4], raw[1::4], raw[last::4]
    row = width * 3
    data = b"".join(b"\0" + bytes(rgb[r * row:(r + 1) * row]) for r in range(height))

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(data, 6)) + chunk(b"IEND", b""))


def screenshot(step: int = 1) -> bytes:
    """A PNG of the screen as people see it; step 2 takes every second pixel (a quarter of the size)."""
    pixels, width, height, stride, shm_format, y_invert, transform = capture()
    words, width, height = as_seen(pixels, width, height, stride, y_invert, transform, step)
    return png(words, width, height, shm_format)
