import asyncio
import socket
import stat
import struct
import zlib
from types import SimpleNamespace

import pytest
from rag_repo.api import mermaid


class FakeWriter:
    def __init__(self):
        self.payload = b""
        self.closed = False

    def write(self, payload):
        self.payload += payload

    async def drain(self):
        pass

    def close(self):
        self.closed = True

    async def wait_closed(self):
        pass


def test_renderer_requires_safe_directory_and_socket():
    def endpoint(directory_mode=0o710, socket_mode=0o660):
        directory = SimpleNamespace(
            st_mode=stat.S_IFDIR | directory_mode, st_uid=10001, st_gid=1000
        )
        endpoint_stat = SimpleNamespace(
            st_mode=stat.S_IFSOCK | socket_mode, st_uid=10001, st_gid=1000
        )
        return SimpleNamespace(
            parent=SimpleNamespace(lstat=lambda: directory), lstat=lambda: endpoint_stat
        )

    mermaid._validate_socket_path(endpoint())
    with pytest.raises(OSError):
        mermaid._validate_socket_path(endpoint(directory_mode=0o730))
    with pytest.raises(OSError):
        mermaid._validate_socket_path(endpoint(socket_mode=0o666))


def test_renderer_rejects_wrong_peer(monkeypatch):
    monkeypatch.setattr(socket, "SO_PEERCRED", 17, raising=False)

    class Peer:
        def getsockopt(self, *_args):
            return struct.pack("3i", 1, 10002, 1000)

    writer = SimpleNamespace(get_extra_info=lambda _name: Peer())
    with pytest.raises(OSError, match="identity"):
        mermaid._validate_peer(writer)


@pytest.mark.parametrize(
    "response",
    [
        b"\0\0\0\0",
        struct.pack(">I", mermaid.MAX_PNG_BYTES + 1),
        struct.pack(">I", 32) + b"short",
        struct.pack(">I", 24) + b"not a PNG".ljust(24, b"\0"),
    ],
)
def test_renderer_rejects_bad_frames_and_closes_connection(monkeypatch, response):
    writer = FakeWriter()

    async def connect(_path):
        reader = asyncio.StreamReader()
        reader.feed_data(response)
        reader.feed_eof()
        return reader, writer

    monkeypatch.setattr(mermaid, "_validate_socket_path", lambda _path: None)
    monkeypatch.setattr(mermaid, "_validate_peer", lambda _writer: None)
    monkeypatch.setattr(asyncio, "open_unix_connection", connect, raising=False)
    with pytest.raises(OSError):
        asyncio.run(mermaid.render_mermaid_png("graph TD\nA-->B"))
    assert writer.closed


def test_renderer_receives_png_and_closes_connection(monkeypatch):
    writer = FakeWriter()

    def chunk(name, data):
        return (
            struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
        )

    png = (
        mermaid.PNG_SIGNATURE
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\0\xff\xff\xff\xff"))
        + chunk(b"IEND", b"")
    )

    async def connect(_path):
        reader = asyncio.StreamReader()
        reader.feed_data(struct.pack(">I", len(png)) + png)
        reader.feed_eof()
        return reader, writer

    monkeypatch.setattr(mermaid, "_validate_socket_path", lambda _path: None)
    monkeypatch.setattr(mermaid, "_validate_peer", lambda _writer: None)
    monkeypatch.setattr(asyncio, "open_unix_connection", connect, raising=False)
    assert asyncio.run(mermaid.render_mermaid_png("a")) == png
    assert writer.payload == b"\0\0\0\1a"
    assert writer.closed


def test_renderer_timeout_closes_socket(monkeypatch):
    writer = FakeWriter()

    async def connect(_path):
        return asyncio.StreamReader(), writer

    monkeypatch.setattr(mermaid, "_validate_socket_path", lambda _path: None)
    monkeypatch.setattr(mermaid, "_validate_peer", lambda _writer: None)
    monkeypatch.setattr(mermaid, "RENDER_TIMEOUT", 0.01)
    monkeypatch.setattr(asyncio, "open_unix_connection", connect, raising=False)
    with pytest.raises(OSError, match="timed out"):
        asyncio.run(mermaid.render_mermaid_png("a"))
    assert writer.closed
