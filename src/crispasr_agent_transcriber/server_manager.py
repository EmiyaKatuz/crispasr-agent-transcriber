from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass, field
from ipaddress import ip_address
from pathlib import Path

import httpx

from .client import server_trusts_environment, validate_server_url
from .crispasr_manager import BIN_DIR as DEFAULT_BIN_DIR
from .crispasr_manager import EXE_NAME, find_binary
from .errors import ServerError
from .local_paths import resolve_local_path
from .managed_transport import ManagedTransport
from .profiles import TranscriptionProfile


@dataclass
class ManagedCrispASRServer:
    profile: TranscriptionProfile
    crispasr_bin: str = "crispasr"
    model: str | None = None
    host: str = "127.0.0.1"
    port: int = 8080
    keep_server: bool = False
    startup_timeout_seconds: float = 120.0
    extra_args: list[str] = field(default_factory=list)
    process: subprocess.Popen | None = None

    @property
    def base_url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"http://{host}:{self.port}"

    @classmethod
    def with_auto_install(
        cls,
        profile: TranscriptionProfile,
        *,
        model: str | None = None,
        host: str = "127.0.0.1",
        port: int = 8080,
        keep_server: bool = False,
        bin_dir: str | None = None,
        crispasr_bin: str | None = None,
        **kwargs,
    ) -> ManagedCrispASRServer:
        default_names = {None, "crispasr", EXE_NAME}
        bin_path = None
        if crispasr_bin in default_names:
            bin_path = find_binary(bin_dir=Path(bin_dir) if bin_dir else DEFAULT_BIN_DIR)
        selected_bin = (
            crispasr_bin
            if crispasr_bin not in default_names
            else str(bin_path) if bin_path else crispasr_bin or EXE_NAME
        )
        return cls(
            profile=profile,
            crispasr_bin=selected_bin,
            model=model,
            host=host,
            port=port,
            keep_server=keep_server,
            **kwargs,
        )

    def build_command(self) -> list[str]:
        if self.host.lower() == "localhost":
            self.host = "127.0.0.1"
        try:
            address = ip_address(self.host)
        except ValueError:
            raise ServerError("Managed servers require a loopback bind address.") from None
        if not address.is_loopback or "%" in str(address):
            raise ServerError("Managed servers require a loopback bind address.")
        if any(arg.split("=", 1)[0] in {"--host", "--port"} for arg in self.extra_args):
            raise ServerError("Configure the managed address using host and port.")
        return [
            *self.profile.server_command(
                crispasr_bin=self.crispasr_bin,
                model=str(resolve_local_path(self.model)) if self.model and self.model != "auto"
                else self.model,
                host=self.host,
                port=self.port,
            ),
            *self.extra_args,
        ]

    def start(self) -> str:
        if self.process is not None:
            return self.base_url
        command = self.build_command()
        try:
            self.process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace",
                shell=False,
            )
        except FileNotFoundError as exc:
            raise ServerError(
                "CrispASR binary was not found; install CrispASR or pass --crispasr-bin.",
                command=command,
            ) from exc
        try:
            self._wait_for_health()
        except BaseException:
            self.stop(force=True)
            raise
        return self.base_url

    def transport(self) -> ManagedTransport:
        if self.process is None:
            raise ServerError("Managed CrispASR process has not been started.")
        return ManagedTransport(self.process)

    def _wait_for_health(self) -> None:
        base_url = validate_server_url(self.base_url, allow_remote=True)
        deadline = time.monotonic() + self.startup_timeout_seconds
        last_error = ""
        while time.monotonic() < deadline:
            if self.process and self.process.poll() is not None:
                stdout, stderr = self.process.communicate(timeout=1)
                raise ServerError(
                    "CrispASR server exited before it became ready.",
                    command=self.build_command(),
                    stdout=stdout[-2000:],
                    stderr=stderr[-2000:],
                )
            try:
                with httpx.Client(
                    transport=self.transport(), timeout=2.0,
                    trust_env=server_trusts_environment(base_url),
                ) as client:
                    response = client.get(f"{base_url}/health")
                if response.status_code == 200:
                    if self.process.poll() is not None:
                        raise ServerError("Managed CrispASR process exited during readiness.")
                    return
                last_error = response.text[:500]
            except httpx.HTTPError as exc:
                last_error = str(exc)
            time.sleep(0.5)
        raise ServerError(
            "Timed out waiting for CrispASR server to become ready.",
            command=self.build_command(),
            last_error=last_error,
        )

    def stop(self, *, force: bool = False) -> None:
        if (self.keep_server and not force) or self.process is None:
            return
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
        self.process = None

    def __enter__(self) -> ManagedCrispASRServer:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()
