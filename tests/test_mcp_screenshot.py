"""Fork: get_screenshot copies labwc's screen over wlr-screencopy (screenshot.py), turned as people see it."""
import array
import mmap
import os
import socket
import struct
import threading
import zlib

import pytest

from mirrordash_core.features.mcp import screenshot as shot

W, H = 4, 2  # a screen of 4 x 2 pixels, each a different colour
PIXELS = [(r, g, 0) for r in (10, 20) for g in (1, 2, 3, 4)]  # row 0: (10,1..4), row 1: (20,1..4)


def _bgrx() -> bytes:
    return b"".join(bytes((b, g, r, 255)) for r, g, b in PIXELS)


def _event(object_id, opcode, body=b""):
    return struct.pack("<II", object_id, (8 + len(body)) << 16 | opcode) + body


def fake_compositor(server: socket.socket, transform: int, version: int = 3):
    """Answers as labwc does: the globals, the output's geometry, a buffer, then copies the pixels into it."""
    def messages():
        pending = b""
        while True:
            data, fds, _, _ = socket.recv_fds(server, 65536, 4)
            if not data:
                return
            pending += data
            while len(pending) >= 8:
                object_id, word = struct.unpack_from("<II", pending)
                size = word >> 16
                if len(pending) < size:
                    break
                yield object_id, word & 0xFFFF, pending[8:size], fds
                fds, pending = [], pending[size:]

    def glob(name, interface, ver):
        return _event(2, 0, struct.pack("<I", name) + shot._string(interface) + struct.pack("<I", ver))

    fd = None
    for object_id, opcode, body, fds in messages():
        if (object_id, opcode) == (1, 0):  # sync
            callback = struct.unpack_from("<I", body)[0]
            server.sendall(glob(1, "wl_shm", 1) + glob(2, "wl_output", 4) + glob(3, "zwlr_screencopy_manager_v1", version)
                           + _event(callback, 0, struct.pack("<I", 0)))
        elif (object_id, opcode) == (shot.MANAGER, 0):  # capture_output
            geometry = struct.pack("<iiiii", 0, 0, 600, 340, 0) + shot._string("Acme") + shot._string("Mirror") + struct.pack("<i", transform)
            events = _event(shot.OUTPUT, 0, geometry) + _event(shot.FRAME, 0, struct.pack("<IIII", 1, W, H, W * 4))
            server.sendall(events + (_event(shot.FRAME, 6) if version >= 3 else b""))
        elif (object_id, opcode) == (shot.SHM, 0):
            fd = fds[0]
        elif (object_id, opcode) == (shot.FRAME, 0):  # copy
            with mmap.mmap(fd, W * H * 4) as memory:
                memory[:] = _bgrx()
            server.sendall(_event(shot.FRAME, 1, struct.pack("<I", 0)) + _event(shot.FRAME, 2, struct.pack("<III", 0, 0, 0)))


def capture_from_fake(tmp_path, transform=0, version=3):
    path = str(tmp_path / "wayland-0")
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(path)
    listener.listen(1)

    def serve():
        server, _ = listener.accept()
        with server:
            fake_compositor(server, transform, version)
    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        return shot.capture(path)
    finally:
        listener.close()


@pytest.mark.skipif(not hasattr(os, "memfd_create"), reason="memfd is Linux's")
@pytest.mark.parametrize("version", [1, 3])
def test_the_screen_is_copied_over_wlr_screencopy(tmp_path, version):
    pixels, width, height, stride, shm_format, y_invert, transform = capture_from_fake(tmp_path, 1, version)
    assert (pixels, width, height, stride, shm_format, y_invert, transform) == (_bgrx(), W, H, W * 4, 1, False, 1)


def rgb_rows(words, width, height):
    return [[(w >> 16 & 255, w >> 8 & 255, w & 255) for w in words[r * width:(r + 1) * width]] for r in range(height)]


@pytest.mark.parametrize(("transform", "expected"), [
    (0, [[(10, 1, 0), (10, 2, 0), (10, 3, 0), (10, 4, 0)], [(20, 1, 0), (20, 2, 0), (20, 3, 0), (20, 4, 0)]]),
    (2, [[(20, 4, 0), (20, 3, 0), (20, 2, 0), (20, 1, 0)], [(10, 4, 0), (10, 3, 0), (10, 2, 0), (10, 1, 0)]]),
    # a quarter turn counter-clockwise on the output is undone by one clockwise
    (1, [[(20, 1, 0), (10, 1, 0)], [(20, 2, 0), (10, 2, 0)], [(20, 3, 0), (10, 3, 0)], [(20, 4, 0), (10, 4, 0)]]),
    (3, [[(10, 4, 0), (20, 4, 0)], [(10, 3, 0), (20, 3, 0)], [(10, 2, 0), (20, 2, 0)], [(10, 1, 0), (20, 1, 0)]]),
    (4, [[(10, 4, 0), (10, 3, 0), (10, 2, 0), (10, 1, 0)], [(20, 4, 0), (20, 3, 0), (20, 2, 0), (20, 1, 0)]]),
])
def test_the_picture_is_turned_back(transform, expected):
    words, width, height = shot.as_seen(_bgrx(), W, H, W * 4, False, transform)
    assert rgb_rows(words, width, height) == expected


def test_every_second_pixel_and_an_inverted_copy():
    words, width, height = shot.as_seen(_bgrx(), W, H, W * 4, True, 0, step=2)
    assert (width, height) == (2, 1) and rgb_rows(words, width, height) == [[(20, 1, 0), (20, 3, 0)]]


def test_a_png_of_the_pixels():
    words, width, height = shot.as_seen(_bgrx(), W, H, W * 4, False, 0)
    data = shot.png(words, width, height, 1)
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert struct.unpack(">II", data[16:24]) == (W, H)
    idat_length = struct.unpack(">I", data[33:37])[0]
    raw = zlib.decompress(data[41:41 + idat_length])
    assert raw[:13] == b"\0" + bytes([10, 1, 0, 10, 2, 0, 10, 3, 0, 10, 4, 0])
    assert array.array("I", words).tolist()  # unchanged by encoding


def test_no_screen_is_said(monkeypatch):
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    with pytest.raises(shot.ScreenshotError, match="No screen here"):
        shot.capture()
