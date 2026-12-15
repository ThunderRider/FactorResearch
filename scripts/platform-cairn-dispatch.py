"""Inject a deterministic quant driver into an unmodified Cairn Dispatcher for M0."""

from __future__ import annotations

import sys
from pathlib import Path

from cairn.cli import main
from cairn.dispatcher.workers.adapters.mock import MockDriver
from cairn.dispatcher.workers.base import DriverResult
from cairn.dispatcher.workers.registry import LOCAL_DRIVERS


class QuantProbeDriver(MockDriver):
    def local_binary(self) -> str:
        return str(self.bwrap)

    def build_execute(self, worker, prompt: str, session: str | None) -> DriverResult:
        command = [
            str(self.bwrap), "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev",
            "--tmpfs", "/tmp", "--chdir", "/tmp", "--ro-bind", str(self.script), "/worker.py",
            "--ro-bind", str(self.state / "platform.sock"), "/platform.sock",
            "--ro-bind", str(self.state / "worker.token"), "/worker.token",
            "/usr/bin/python3", "-I", "/worker.py", prompt, str(self.sentinel), self.profile,
        ]
        return DriverResult(argv=command, session=session)

    def supports_conclude(self) -> bool:
        return False


if __name__ == "__main__":
    driver = QuantProbeDriver()
    binary, state, sentinel, driver.profile = sys.argv[1:5]
    driver.bwrap, driver.state, driver.sentinel = map(Path, (binary, state, sentinel))
    driver.script = Path(__file__).with_name("platform-quant-worker.py").resolve()
    LOCAL_DRIVERS["mock"] = driver
    del sys.argv[1:5]
    main()
