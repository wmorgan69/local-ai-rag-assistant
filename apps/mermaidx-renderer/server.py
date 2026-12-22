"""Linux-only authenticated Unix socket service, one isolated child per request."""

import asyncio
import contextlib
import os
import signal
import socket
import stat
import struct
import sys
from pathlib import Path

MAX_SOURCE_BYTES = 4096
MAX_PNG_BYTES = 4 * 1024 * 1024
MAX_STDERR_BYTES = 4096
DEADLINE = 12.0
SOCKET_PATH = Path("/run/mermaid/renderer.sock")
WORKER_PATH = Path(__file__).with_name("worker.py")


class PipeEndpoint:
    """The minimal self-pipe interface used by CPython's selector loop."""

    def __init__(self, descriptor: int) -> None:
        self.descriptor = descriptor

    def fileno(self) -> int:
        return self.descriptor

    def recv(self, size: int) -> bytes:
        return os.read(self.descriptor, size)

    def send(self, data: bytes) -> int:
        return os.write(self.descriptor, data)

    def close(self) -> None:
        if self.descriptor != -1:
            os.close(self.descriptor)
            self.descriptor = -1


class PipeSelectorEventLoop(asyncio.SelectorEventLoop):
    """Keep asyncio's signal/thread wakeup semantics without any socketpair."""

    def _make_self_pipe(self) -> None:
        read_fd, write_fd = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        self._ssock = PipeEndpoint(read_fd)
        self._csock = PipeEndpoint(write_fd)
        self._internal_fds += 1
        self._add_reader(self._ssock.fileno(), self._read_from_self)


def authorized_peer(sock: socket.socket | None) -> bool:
    if sys.platform != "linux" or sock is None or not hasattr(socket, "SO_PEERCRED"):
        return False
    try:
        _, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        return uid == 1000
    except (OSError, ValueError, struct.error):
        return False


async def run_worker(
    source: bytes, *, command: list[str] | None = None, timeout: float = DEADLINE
) -> bytes:
    process = await asyncio.create_subprocess_exec(
        *(command or [sys.executable, "-I", str(WORKER_PATH)]),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"},
        start_new_session=sys.platform == "linux",
        limit=65536,
    )

    async def bounded_read(stream: asyncio.StreamReader, cap: int) -> bytes:
        result = bytearray()
        while chunk := await stream.read(65536):
            if len(result) + len(chunk) > cap:
                raise ValueError("child output exceeded limit")
            result.extend(chunk)
        return bytes(result)

    async def collect() -> bytes:
        process.stdin.write(source)
        await process.stdin.drain()
        process.stdin.close()
        readers = [
            asyncio.create_task(bounded_read(process.stdout, MAX_PNG_BYTES)),
            asyncio.create_task(bounded_read(process.stderr, MAX_STDERR_BYTES)),
        ]
        try:
            stdout, _ = await asyncio.gather(*readers)
        finally:
            for reader in readers:
                reader.cancel()
            await asyncio.gather(*readers, return_exceptions=True)
        code = await process.wait()
        if code != 0 or not stdout.startswith(b"\x89PNG\r\n\x1a\n"):
            return b""
        # Validate framing and dimensions again before crossing the socket boundary.
        import importlib.util

        spec = importlib.util.spec_from_file_location("png_validator", WORKER_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if len(stdout) < 33:
            return b""
        width, height = struct.unpack_from(">II", stdout, 16)
        if not (
            0 < width <= module.MAX_DIMENSION
            and 0 < height <= module.MAX_DIMENSION
            and width * height <= module.MAX_PIXELS
        ):
            return b""
        module.validate_png(stdout, width, height)
        return stdout

    task = asyncio.create_task(collect())
    try:
        return await asyncio.wait_for(task, timeout)
    except (TimeoutError, ValueError, OSError):
        return b""
    finally:
        task.cancel()
        if sys.platform == "linux":
            # Kill the entire session, including descendants even after the leader exits.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
        elif process.returncode is None:
            process.kill()
        # Close pipes before waiting: a cancelled reader can leave a full pipe
        # paused, which would otherwise prevent asyncio from finishing the wait.
        process._transport.close()
        await process.wait()
        with contextlib.suppress(asyncio.CancelledError, ValueError, OSError):
            await task


class Renderer:
    def __init__(self) -> None:
        self.busy = False
        self.tasks: set[asyncio.Task] = set()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if not authorized_peer(writer.get_extra_info("socket")):
            writer.close()
            await writer.wait_closed()
            return
        task = asyncio.current_task()
        self.tasks.add(task)
        try:
            await self.handle_verified(reader, writer)
        finally:
            self.tasks.discard(task)

    async def handle_verified(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        acquired = not self.busy
        if acquired:
            self.busy = True
        render_task = None
        disconnect_task = None
        result = b""
        try:
            if acquired:
                async with asyncio.timeout(DEADLINE):
                    size = struct.unpack(">I", await reader.readexactly(4))[0]
                    if not 0 < size <= MAX_SOURCE_BYTES:
                        raise ValueError("invalid frame")
                    source = await reader.readexactly(size)
                    source.decode("utf-8", errors="strict")
                    render_task = asyncio.create_task(run_worker(source))
                    disconnect_task = asyncio.create_task(reader.read(1))
                    done, _ = await asyncio.wait(
                        {render_task, disconnect_task}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if disconnect_task in done:
                        raise ValueError("disconnected or extra input")
                    result = render_task.result()
            writer.write(struct.pack(">I", len(result)) + result)
            await asyncio.wait_for(writer.drain(), 1)
        except (ValueError, OSError, TimeoutError, asyncio.IncompleteReadError):
            with contextlib.suppress(OSError, TimeoutError):
                writer.write(b"\0\0\0\0")
                await asyncio.wait_for(writer.drain(), 1)
        finally:
            for task in (render_task, disconnect_task):
                if task is not None:
                    task.cancel()
            for task in (render_task, disconnect_task):
                if task is not None:
                    with contextlib.suppress(asyncio.CancelledError, ValueError, OSError):
                        await task
            if acquired:
                self.busy = False
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()


def verify_environment() -> None:
    if sys.platform != "linux" or (os.getuid(), os.getgid()) != (10001, 1000):
        raise RuntimeError("unsupported service identity")
    directory = SOCKET_PATH.parent.lstat()
    if (
        not stat.S_ISDIR(directory.st_mode)
        or (directory.st_uid, directory.st_gid) != (10001, 1000)
        or stat.S_IMODE(directory.st_mode) != 0o710
        or SOCKET_PATH.exists()
        or SOCKET_PATH.is_symlink()
    ):
        raise RuntimeError("unsafe socket directory")
    status = dict(
        line.split(":", 1)
        for line in Path("/proc/self/status").read_text().splitlines()
        if ":" in line
    )
    if (
        status.get("NoNewPrivs", "").strip() != "1"
        or status.get("Seccomp", "").strip() != "2"
        or any(int(status.get(key, "1").strip(), 16) for key in ("CapEff", "CapPrm", "CapBnd"))
        or not os.statvfs("/").f_flag & os.ST_RDONLY
        or {p.name for p in Path("/sys/class/net").iterdir()} != {"lo"}
    ):
        raise RuntimeError("unverified container restrictions")


async def serve() -> None:
    verify_environment()
    renderer = Renderer()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    server = None
    owned_socket = None
    try:
        os.umask(0o117)
        server = await asyncio.start_unix_server(
            renderer.handle, path=str(SOCKET_PATH), backlog=4, limit=8192
        )
        os.chmod(SOCKET_PATH, 0o660)
        info = SOCKET_PATH.lstat()
        if (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (10001, 1000, 0o660):
            raise RuntimeError("unsafe socket identity")
        owned_socket = info.st_ino
        await stop.wait()
    finally:
        if server is not None:
            server.close()
            await server.wait_closed()
        for task in tuple(renderer.tasks):
            task.cancel()
        await asyncio.gather(*renderer.tasks, return_exceptions=True)
        if owned_socket is not None and SOCKET_PATH.lstat().st_ino == owned_socket:
            SOCKET_PATH.unlink()


def main() -> int:
    try:
        if sys.platform != "linux" or sys.version_info[:2] != (3, 11):
            raise RuntimeError("unsupported renderer runtime")
        with asyncio.Runner(loop_factory=PipeSelectorEventLoop) as runner:
            runner.run(serve())
    except Exception:
        print("Renderer stopped: unverifiable service conditions.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
