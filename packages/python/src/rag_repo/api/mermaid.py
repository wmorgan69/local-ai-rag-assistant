"""Client for the restricted local Mermaid renderer."""

from __future__ import annotations

import asyncio
import socket
import stat
import struct
import zlib
from pathlib import Path

SOCKET_PATH = Path("/run/mermaid/renderer.sock")
MAX_SOURCE_BYTES = 4096
MAX_PNG_BYTES = 4 * 1024 * 1024
MAX_DIMENSION = 2048
RENDERER_UID = 10001
RENDERER_GID = 1000
RENDER_TIMEOUT = 12.0
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _validate_socket_path(path: Path) -> None:
    directory = path.parent.lstat()
    endpoint = path.lstat()
    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid != RENDERER_UID
        or directory.st_gid != RENDERER_GID
        or stat.S_IMODE(directory.st_mode) != 0o710
        or not stat.S_ISSOCK(endpoint.st_mode)
        or endpoint.st_uid != RENDERER_UID
        or endpoint.st_gid != RENDERER_GID
        or stat.S_IMODE(endpoint.st_mode) != 0o660
    ):
        raise OSError("Renderer socket permissions are unsafe.")


def _validate_peer(writer: asyncio.StreamWriter) -> None:
    peer_socket = writer.get_extra_info("socket")
    if peer_socket is None or not hasattr(socket, "SO_PEERCRED"):
        raise OSError("Renderer peer identity is unavailable.")
    credentials = peer_socket.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    _pid, uid, gid = struct.unpack("3i", credentials)
    if uid != RENDERER_UID or gid != RENDERER_GID:
        raise OSError("Renderer peer identity is invalid.")


def _validate_png(png: bytes) -> None:
    if len(png) < 45 or len(png) > MAX_PNG_BYTES or not png.startswith(PNG_SIGNATURE):
        raise OSError("Renderer returned an invalid PNG.")
    offset = len(PNG_SIGNATURE)
    seen_header = False
    seen_data = False
    data_ended = False
    chunks = 0
    while offset + 12 <= len(png):
        chunks += 1
        if chunks > 4096:
            raise OSError("Renderer returned an invalid PNG.")
        size = struct.unpack_from(">I", png, offset)[0]
        end = offset + 12 + size
        if end > len(png):
            raise OSError("Renderer returned a truncated PNG.")
        kind = png[offset + 4 : offset + 8]
        chunk = png[offset + 8 : end - 4]
        if zlib.crc32(kind + chunk) != struct.unpack_from(">I", png, end - 4)[0]:
            raise OSError("Renderer returned an invalid PNG.")
        if not seen_header:
            if kind != b"IHDR" or size != 13:
                raise OSError("Renderer returned an invalid PNG.")
            width, height = struct.unpack_from(">II", chunk)
            if not (0 < width <= MAX_DIMENSION and 0 < height <= MAX_DIMENSION):
                raise OSError("Renderer returned an oversized PNG.")
            seen_header = True
        elif kind == b"IDAT":
            if data_ended:
                raise OSError("Renderer returned an invalid PNG.")
            seen_data = True
        elif kind == b"IEND":
            if size != 0 or not seen_data or end != len(png):
                raise OSError("Renderer returned an invalid PNG.")
            return
        else:
            if not (kind[0] & 0x20):
                raise OSError("Renderer returned an invalid PNG.")
            if seen_data:
                data_ended = True
        offset = end
    raise OSError("Renderer returned an incomplete PNG.")


async def render_mermaid_png(source: str) -> bytes:
    encoded = source.encode("utf-8", errors="strict")
    if not encoded or len(encoded) > MAX_SOURCE_BYTES:
        raise ValueError("Invalid Mermaid source size.")
    connect = getattr(asyncio, "open_unix_connection", None)
    if connect is None:
        raise OSError("Renderer transport is unavailable on this platform.")
    _validate_socket_path(SOCKET_PATH)
    writer = None
    try:
        async with asyncio.timeout(RENDER_TIMEOUT):
            reader, writer = await connect(str(SOCKET_PATH))
            _validate_peer(writer)
            writer.write(struct.pack(">I", len(encoded)) + encoded)
            await writer.drain()
            size = struct.unpack(">I", await reader.readexactly(4))[0]
            if not 0 < size <= MAX_PNG_BYTES:
                raise OSError("Renderer could not produce a preview.")
            png = await reader.readexactly(size)
            _validate_png(png)
            return png
    except (TimeoutError, asyncio.IncompleteReadError) as exc:
        raise OSError("Renderer request failed or timed out.") from exc
    finally:
        if writer is not None:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
            except (OSError, TimeoutError):
                pass
