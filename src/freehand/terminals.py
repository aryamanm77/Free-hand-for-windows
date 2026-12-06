"""User-operated PTYs. They do not send commands or output to the agent."""
from __future__ import annotations

import codecs
import os
import select
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any


class _WinPtyProcess:
    def __init__(self, pty: Any) -> None:
        self._pty = pty

    def poll(self) -> int | None:
        if self._pty.isalive():
            return None
        return self._pty.exitstatus if self._pty.exitstatus is not None else 0


class Terminal:
    def __init__(self, cwd: Path, owner: str) -> None:
        self.id, self.owner, self.cwd, self.name = uuid.uuid4().hex, owner, str(cwd), ""
        self.lock = threading.Lock()
        self.output, self.offset = "", 0
        self.started = time.time()
        self._pty: Any = None
        if os.name == "nt":
            try:
                from winpty import PtyProcess
            except ImportError as exc:
                raise ValueError("Integrated terminals on Windows require pywinpty.") from exc
            shell = (shutil.which("pwsh") or shutil.which("powershell")
                     or os.environ.get("COMSPEC") or "cmd.exe")
            env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor"}
            self._pty = PtyProcess.spawn(shell, cwd=str(cwd), env=env, dimensions=(30, 100))
            self.process: Any = _WinPtyProcess(self._pty)
            threading.Thread(target=self._read_win, daemon=True, name="freehand-terminal").start()
            return
        if os.name != "posix":
            raise ValueError("Integrated terminals currently require macOS, Linux, or Windows.")
        import fcntl
        import termios
        self.fd, slave = os.openpty()
        try:
            os.set_blocking(self.fd, False)
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
            shell = os.environ.get("SHELL") or "/bin/bash"
            env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor"}
            command = ([sys.executable, "__terminal__", shell] if getattr(sys, "frozen", False)
                       else [sys.executable, "-m", "freehand.terminal_child", shell])
            self.process = subprocess.Popen(command, cwd=cwd, stdin=slave, stdout=slave, stderr=slave,
                                            start_new_session=True, env=env)
        except BaseException:
            os.close(self.fd)
            raise
        finally:
            os.close(slave)
        threading.Thread(target=self._read, daemon=True, name="freehand-terminal").start()

    def _read_win(self) -> None:
        try:
            while True:
                try:
                    data = self._pty.read(16384)
                except EOFError:
                    break
                if not data:
                    break
                with self.lock:
                    self.output += data
                    cut = max(0, len(self.output) - 1_000_000)
                    self.output = self.output[cut:]
                    self.offset += cut
        except OSError:
            pass
        finally:
            try:
                self._pty.close()
            except Exception:  # noqa: BLE001
                pass

    def _read(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            while True:
                select.select([self.fd], [], [])
                try:
                    data = os.read(self.fd, 16384)
                except BlockingIOError:
                    continue
                if not data:
                    break
                with self.lock:
                    self.output += decoder.decode(data)
                    cut = max(0, len(self.output) - 1_000_000)
                    self.output = self.output[cut:]
                    self.offset += cut
        except OSError:
            pass
        finally:
            self.process.wait()
            os.close(self.fd)

    def read(self, after: int = 0) -> dict[str, Any]:
        with self.lock:
            return {"id": self.id, "cwd": self.cwd, "owner": self.owner, "started": self.started, "name": self.name,
                    "output": self.output[max(0, after - self.offset):], "reset": after < self.offset,
                    "cursor": self.offset + len(self.output), "exit": self.process.poll()}

    def write(self, text: str) -> None:
        if self.process.poll() is not None:
            raise ValueError("This terminal has exited. Start a new terminal.")
        data = text.encode()
        if len(data) > 65536:
            raise ValueError("Terminal input is limited to 64 KB.")
        if self._pty is not None:
            try:
                self._pty.write(text)
            except OSError:
                raise ValueError("This terminal has closed.") from None
            return
        deadline = time.monotonic() + 2
        while data:
            if time.monotonic() >= deadline:
                raise ValueError("Terminal input is blocked; only part of the paste may have been accepted.")
            try:
                data = data[os.write(self.fd, data):]
            except BlockingIOError:
                select.select([], [self.fd], [], 0.1)
            except OSError:
                raise ValueError("This terminal has closed.") from None

    def resize(self, rows: int, cols: int) -> None:
        if self._pty is not None:
            if self.process.poll() is None:
                self._pty.setwinsize(max(2, min(rows, 200)), max(10, min(cols, 500)))
            return
        import fcntl
        import termios
        if self.process.poll() is None:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ,
                        struct.pack("HHHH", max(2, min(rows, 200)), max(10, min(cols, 500)), 0, 0))
            os.killpg(self.process.pid, signal.SIGWINCH)

    def close(self) -> None:
        if self._pty is not None:
            if self.process.poll() is not None:
                return
            try:
                self._pty.terminate(force=True)
            except Exception:  # noqa: BLE001
                pass
            return
        if self.process.poll() is not None:
            return
        try:
            os.killpg(self.process.pid, signal.SIGHUP)
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait(timeout=2)
        except ProcessLookupError:
            pass
