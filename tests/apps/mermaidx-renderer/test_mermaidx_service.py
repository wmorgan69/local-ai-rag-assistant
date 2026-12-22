import asyncio
import importlib.util
import struct
import sys
from pathlib import Path

import pytest

SERVER_PATH = Path(__file__).parents[3] / "apps" / "mermaidx-renderer" / "server.py"


def load_server():
    spec = importlib.util.spec_from_file_location("mermaidx_server", SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_child_timeout_and_output_caps():
    server = load_server()

    async def check():
        assert (
            await server.run_worker(
                b"graph TD; A-->B",
                command=[sys.executable, "-c", "import time; time.sleep(60)"],
                timeout=0.1,
            )
            == b""
        )
        assert (
            await server.run_worker(
                b"x",
                command=[sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'x'*5000000)"],
            )
            == b""
        )
        assert (
            await server.run_worker(
                b"x",
                command=[sys.executable, "-c", "import sys; sys.stderr.buffer.write(b'x'*100000)"],
            )
            == b""
        )

    asyncio.run(check())


def test_child_cancellation_reaps_process(monkeypatch):
    server = load_server()
    processes = []
    create = asyncio.create_subprocess_exec

    async def record(*args, **kwargs):
        process = await create(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", record)

    async def check():
        task = asyncio.create_task(
            server.run_worker(b"x", command=[sys.executable, "-c", "import time; time.sleep(60)"])
        )
        while not processes:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert processes[0].returncode is not None

    asyncio.run(check())


@pytest.mark.parametrize(
    "frame",
    [
        struct.pack(">I", 0),
        struct.pack(">I", 4097),
        struct.pack(">I", 1) + b"\xff",
        b"\0\0",
        struct.pack(">I", 1),
    ],
)
def test_bad_frame_fails_closed(frame):
    server = load_server()

    class Writer:
        def __init__(self):
            self.data = b""

        def write(self, data):
            self.data += data

        async def drain(self):
            pass

        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def check():
        reader = asyncio.StreamReader()
        reader.feed_data(frame)
        reader.feed_eof()
        writer = Writer()
        await server.Renderer().handle_verified(reader, writer)
        assert writer.data == b"\0\0\0\0"

    asyncio.run(check())


def test_peer_identity_fails_closed():
    server = load_server()
    assert not server.authorized_peer(None)


def test_pipe_wakeup_data_and_close_are_real_io():
    server = load_server()
    import os

    read_fd, write_fd = os.pipe()
    reader = server.PipeEndpoint(read_fd)
    writer = server.PipeEndpoint(write_fd)
    try:
        assert writer.send(b"\0\x0f") == 2
        assert reader.recv(2) == b"\0\x0f"
    finally:
        reader.close()
        writer.close()
    with pytest.raises(OSError):
        os.fstat(read_fd)
    with pytest.raises(OSError):
        os.fstat(write_fd)


def test_incomplete_request_has_actual_deadline(monkeypatch):
    server = load_server()
    monkeypatch.setattr(server, "DEADLINE", 0.02)

    class Writer:
        data = b""

        def write(self, data):
            self.data += data

        async def drain(self):
            pass

        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def check():
        renderer = server.Renderer()
        writer = Writer()
        await asyncio.wait_for(renderer.handle_verified(asyncio.StreamReader(), writer), timeout=1)
        assert writer.data == b"\0\0\0\0"
        assert not renderer.busy

    asyncio.run(check())


def test_disconnect_cancels_child_and_busy_connection_is_rejected(monkeypatch):
    server = load_server()
    started = asyncio.Event()
    cancelled = []

    async def render(_source):
        started.set()
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.append(True)

    monkeypatch.setattr(server, "run_worker", render)

    class Writer:
        data = b""

        def write(self, data):
            self.data += data

        async def drain(self):
            pass

        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def check():
        renderer = server.Renderer()
        reader = asyncio.StreamReader()
        reader.feed_data(struct.pack(">I", 1) + b"x")
        first = asyncio.create_task(renderer.handle_verified(reader, Writer()))
        await started.wait()
        rejected = Writer()
        await renderer.handle_verified(asyncio.StreamReader(), rejected)
        assert rejected.data == b"\0\0\0\0"
        reader.feed_eof()
        await first
        assert cancelled == [True]
        assert not renderer.busy

    asyncio.run(check())
