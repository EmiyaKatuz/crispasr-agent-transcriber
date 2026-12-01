from __future__ import annotations

import json
import socket
import subprocess
import sys
from contextlib import contextmanager
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import psutil
import pytest

from crispasr_agent_transcriber.client import CrispASRClient
from crispasr_agent_transcriber.errors import ServerError
from crispasr_agent_transcriber.managed_transport import ManagedTransport
from crispasr_agent_transcriber.profiles import ENGLISH_PROFILE
from crispasr_agent_transcriber.schemas import TranscriptionOptions
from crispasr_agent_transcriber.server_manager import ManagedCrispASRServer
from crispasr_agent_transcriber.workflow import run_transcription

from .helpers import write_tone_wav
from .test_http_security import local_server


@contextmanager
def child_server(tmp_path, *, close_listener=False):
    receipt = tmp_path / "requests.jsonl"
    process = subprocess.Popen(
        # Windows venv python.exe is a launcher; use the actual interpreter as the direct child.
        [sys._base_executable, "-u", "-m", "tests.fake_asr_server", "--receipt", str(receipt)]
        + (["--close-listener"] if close_listener else []),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, shell=False,
    )
    try:
        port = int(process.stdout.readline())
        yield process, f"http://127.0.0.1:{port}", receipt
    finally:
        process.terminate()
        process.communicate(timeout=5)


def test_owned_connections_allow_health_and_upload_with_reconnect(tmp_path):
    wav = write_tone_wav(tmp_path / "tone.wav")
    with child_server(tmp_path) as (process, url, receipt):
        with CrispASRClient(url, transport=ManagedTransport(process), api_key="test-key") as client:
            assert client.health().backend == "cohere"
            assert client.backends()["backend"] == "cohere"
            assert "hello" in client.transcribe(wav, TranscriptionOptions())[0]
        rows = [json.loads(line) for line in receipt.read_text().splitlines()]
        assert len(rows) == 3
        assert rows[-1]["bytes"] > 0


@pytest.mark.parametrize("method", ["health", "backends", "transcribe"])
def test_unrelated_listener_receives_no_http_or_credentials(tmp_path, method):
    wav = write_tone_wav(tmp_path / "tone.wav")
    with child_server(tmp_path) as (process, _url, _receipt), local_server() as (url, requests):
        with (
            CrispASRClient(
                url, transport=ManagedTransport(process), api_key="private-test-key",
            ) as client,
            pytest.raises(ServerError, match="does not belong"),
        ):
            if method == "transcribe":
                client.transcribe(wav, TranscriptionOptions())
            else:
                getattr(client, method)()
        assert requests == []


def test_owner_query_failure_is_closed(tmp_path, monkeypatch):
    with child_server(tmp_path) as (process, _url, _receipt), local_server() as (url, requests):
        def denied(*args):
            raise psutil.AccessDenied(process.pid)

        monkeypatch.setattr(psutil, "Process", denied)
        with (
            CrispASRClient(url, transport=ManagedTransport(process)) as client,
            pytest.raises(ServerError, match="Cannot verify"),
        ):
            client.health()
        assert requests == []


def test_replacement_listener_is_rejected_on_next_connection(tmp_path):
    wav = write_tone_wav(tmp_path / "tone.wav")
    with (
        child_server(tmp_path, close_listener=True) as (process, url, _receipt),
        CrispASRClient(url, transport=ManagedTransport(process), api_key="secret") as client,
    ):
        assert client.health().backend == "cohere"
        assert process.stdout.readline().strip() == "closed"
        assert process.poll() is None
        with local_server(port=urlsplit(url).port) as (_url, requests):
            with pytest.raises(ServerError, match="does not belong"):
                client.transcribe(wav, TranscriptionOptions())
            assert requests == []


@pytest.mark.parametrize("serves_http", [True, False])
def test_managed_child_startup_and_cleanup(tmp_path, monkeypatch, serves_http):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    command = [sys._base_executable, "-u"]
    if serves_http:
        command += ["-m", "tests.fake_asr_server", "--receipt", str(tmp_path / "receipt"),
                    "--port", str(port)]
    else:
        command += ["-c", "import time; time.sleep(10)"]
    monkeypatch.setattr(ManagedCrispASRServer, "build_command", lambda self: command)
    server = ManagedCrispASRServer(
        ENGLISH_PROFILE, port=port, keep_server=True,
        startup_timeout_seconds=3 if serves_http else 0.1,
    )
    try:
        if serves_http:
            assert server.start() == f"http://127.0.0.1:{port}"
            process = server.process
            server.stop()
            assert process.poll() is None
            server.stop(force=True)
            assert process.poll() is not None
        else:
            with pytest.raises(ServerError, match="Timed out"):
                server.start()
            assert server.process is None
    finally:
        server.stop(force=True)


def test_managed_workflow_uses_verified_transport(tmp_path, monkeypatch):
    wav = write_tone_wav(tmp_path / "tone.wav")
    with child_server(tmp_path) as (process, url, _receipt):
        server = ManagedCrispASRServer(ENGLISH_PROFILE, process=process, keep_server=True)
        monkeypatch.setattr(
            "crispasr_agent_transcriber.workflow._build_server", lambda **kw: (server, url),
        )
        result = run_transcription(
            wav, profile_name="english", manage_server=True, model="local.gguf",
            out_dir=tmp_path / "out", api_key="test-key", keep_server=True,
        )
        assert "hello" in result.text


def test_failed_startup_cleans_child_even_with_keep_server(monkeypatch):
    process = SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda **kw: 0)
    calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: process)

    def failed(_server):
        raise ServerError("identity rejected")

    monkeypatch.setattr(ManagedCrispASRServer, "_wait_for_health", failed)
    process.terminate = lambda: calls.append("terminated")
    server = ManagedCrispASRServer(ENGLISH_PROFILE, keep_server=True)
    with pytest.raises(ServerError):
        server.start()
    assert calls == ["terminated"]
    assert server.process is None


def test_child_exit_during_readiness_is_rejected(monkeypatch):
    state = {"exited": False}
    process = SimpleNamespace(poll=lambda: 0 if state["exited"] else None)

    class Client:
        def __init__(self, **kwargs):
            self.transport = kwargs["transport"]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.transport.close()

        def get(self, url):
            state["exited"] = True
            return httpx.Response(200)

    monkeypatch.setattr(httpx, "Client", Client)
    server = ManagedCrispASRServer(ENGLISH_PROFILE, process=process)
    with pytest.raises(ServerError, match="exited during readiness"):
        server._wait_for_health()
