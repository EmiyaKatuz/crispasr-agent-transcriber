from __future__ import annotations

import json
import os
import socket
import ssl
import threading
import traceback
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from crispasr_mcp import tools

from crispasr_agent_transcriber.cli import main
from crispasr_agent_transcriber.client import CrispASRClient, validate_server_url
from crispasr_agent_transcriber.errors import ServerError
from crispasr_agent_transcriber.profiles import ENGLISH_PROFILE
from crispasr_agent_transcriber.schemas import MediaInfo, TranscriptionOptions
from crispasr_agent_transcriber.server_manager import ManagedCrispASRServer
from crispasr_agent_transcriber.video_understanding import run_video_understanding
from crispasr_agent_transcriber.workflow import run_transcription

from .helpers import write_tone_wav


@contextmanager
def local_server(host="127.0.0.1", port=0):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def respond(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            requests.append((self.command, self.path, dict(self.headers), body))
            payload = json.dumps({"status": "ok", "backend": "cohere", "text": "hello"})
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload.encode())

        do_GET = respond
        do_POST = respond

        def log_message(self, *_args):
            pass

    class Server(ThreadingHTTPServer):
        address_family = socket.AF_INET6 if host == "::1" else socket.AF_INET

    try:
        server = Server((host, port), Handler)
    except OSError:
        if host == "::1":
            pytest.skip("IPv6 loopback is unavailable")
        raise
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    address = f"[{host}]" if host == "::1" else host
    try:
        yield f"http://{address}:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def set_proxy(monkeypatch, proxy):
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(key, proxy)
        monkeypatch.setenv(key.lower(), proxy)
    for key in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
@pytest.mark.parametrize("allow_remote", [False, True])
def test_loopback_requests_bypass_environment_proxy(tmp_path, monkeypatch, host, allow_remote):
    with local_server(host) as (target, target_requests), local_server() as (proxy, proxy_requests):
        set_proxy(monkeypatch, proxy)
        wav = write_tone_wav(tmp_path / "tone.wav")
        with CrispASRClient(target, api_key="synthetic-key", allow_remote=allow_remote) as client:
            assert client.health().backend == "cohere"
            assert client.backends()["backend"] == "cohere"
            client.transcribe(wav, TranscriptionOptions(response_format="json"))
        assert [r[1] for r in target_requests] == [
            "/health", "/backends", "/v1/audio/transcriptions",
        ]
        assert target_requests[-1][2]["Authorization"] == "Bearer synthetic-key"
        assert b"RIFF" in target_requests[-1][3]
        assert proxy_requests == []


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_managed_readiness_bypasses_environment_proxy(monkeypatch, host):
    with local_server(host) as (target, requests), local_server() as (proxy, proxy_requests):
        set_proxy(monkeypatch, proxy)
        server = ManagedCrispASRServer(
            profile=ENGLISH_PROFILE, host=host, port=urlsplit(target).port,
            startup_timeout_seconds=2,
        )
        server.process = SimpleNamespace(pid=os.getpid(), poll=lambda: None)
        server._wait_for_health()
        assert [r[1] for r in requests] == ["/health"]
        assert proxy_requests == []


@pytest.mark.parametrize("url", [
    "http://test-user:test-password@127.0.0.1:8080",
    "http://%74est-user:%74est-password@localhost:8080",
    "http://:test-password@[::1]:8080",
    "http://test-user@localhost:8080",
    "http://@localhost:8080",
    "http://test-user:test-password@[invalid",
    "http://test-user:test-password@localhost:invalid",
    "ftp://test-user:test-password@localhost",
    "http://test-user:test-password@example.invalid",
])
def test_server_url_credentials_are_rejected_without_disclosure(url, monkeypatch):
    def unexpected_client(*_args, **_kwargs):
        pytest.fail("URL must be rejected before constructing an HTTP client")

    monkeypatch.setattr("httpx.Client", unexpected_client)
    with pytest.raises(ServerError) as caught:
        CrispASRClient(url, allow_remote=True)
    rendered = json.dumps(caught.value.to_dict()) + "".join(
        traceback.format_exception(caught.type, caught.value, caught.tb)
    )
    for secret in ("test-user", "test-password", "%74est-user", "%74est-password"):
        assert secret not in rendered
    for entry in (tools.crispasr_health, tools.crispasr_backends):
        result = entry(server_url=url)
        assert result["ok"] is False
        assert result["error"]["code"] == "crispasr_server_error"
        assert "test-password" not in json.dumps(result)


def test_remote_server_requires_opt_in_and_keeps_proxy_support(monkeypatch):
    with local_server() as (proxy, requests):
        set_proxy(monkeypatch, proxy)
        with pytest.raises(ServerError):
            CrispASRClient("http://example.invalid")
        assert requests == []
        with pytest.raises(ServerError, match="HTTPS"):
            CrispASRClient("http://example.invalid", allow_remote=True, api_key="fixture")
        assert requests == []
        with CrispASRClient("https://example.invalid", allow_remote=True) as client:
            assert client.base_url == "https://example.invalid"


def test_local_https_ignores_environment_ca_files(tmp_path, monkeypatch):
    missing_ca = str(tmp_path / "missing-ca.pem")
    monkeypatch.setenv("SSL_CERT_FILE", missing_ca)
    with CrispASRClient("https://localhost"):
        pass
    # The remote opt-in retains its existing environment certificate behavior.
    with pytest.raises(FileNotFoundError):
        CrispASRClient("https://example.invalid", allow_remote=True)


@pytest.mark.parametrize("host", ["localhost", "example.invalid"])
def test_explicit_tls_context_overrides_environment_ca(tmp_path, monkeypatch, host):
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "missing-ca.pem"))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    with CrispASRClient(f"https://{host}", allow_remote=True, ssl_context=context):
        pass


def test_cli_and_transcription_reject_userinfo_before_media_processing(capsys, monkeypatch):
    url = "http://test-user:test-password@localhost:8080"

    def unexpected_media(*_args, **_kwargs):
        pytest.fail("Invalid server URL must be rejected before media processing")

    monkeypatch.setattr("crispasr_agent_transcriber.workflow.prepare_media", unexpected_media)
    with pytest.raises(ServerError):
        run_transcription("missing.wav", server_url=url, profile_name="english")
    code = main(["missing.wav", "--profile", "english", "--server-url", url])
    assert code == 2
    output = capsys.readouterr()
    assert "test-password" not in output.out + output.err
    result = tools.transcribe_audio("missing.wav", profile="english", server_url=url)
    assert result["error"]["code"] == "crispasr_server_error"
    assert "test-password" not in json.dumps(result)


def test_transcription_and_video_outputs_use_validated_url(tmp_path, monkeypatch, caplog):
    wav = write_tone_wav(tmp_path / "tone.wav")
    with local_server() as (target, _requests):
        supplied = target.replace("http://", "HTTP://") + "/"
        result = run_transcription(
            wav, profile_name="english", server_url=supplied,
            api_key="synthetic-secret-key", out_dir=tmp_path / "audio",
        )
        metadata = json.loads(result.metadata_path.read_text(encoding="utf-8"))
        assert result.server_url == metadata["server_url"] == validate_server_url(supplied)
        assert result.server_url == target

        # Exercise the real transcription/output chain; replace only native video operations.
        monkeypatch.setattr(
            "crispasr_agent_transcriber.video_understanding.probe_media",
            lambda path: MediaInfo(kind="video", duration_seconds=1.0),
        )
        monkeypatch.setattr(
            "crispasr_agent_transcriber.video_understanding.capture_keyframes",
            lambda **kwargs: [],
        )
        video = run_video_understanding(
            wav, profile_name="english", server_url=supplied,
            api_key="synthetic-secret-key", out_dir=tmp_path / "video",
        )
        manifest = json.loads(video.manifest_path.read_text(encoding="utf-8"))
        assert manifest["transcription"]["server_url"] == target
        for file in tmp_path.rglob("*.json"):
            assert "synthetic-secret-key" not in file.read_text(encoding="utf-8")
        assert "synthetic-secret-key" not in caplog.text


@pytest.mark.parametrize("host", ["0.0.0.0", "::"])
def test_managed_bind_is_validated_before_start(monkeypatch, host):
    monkeypatch.setattr("subprocess.Popen", lambda *_a, **_kw: pytest.fail("unexpected process"))
    server = ManagedCrispASRServer(ENGLISH_PROFILE, host=host, keep_server=True)
    with pytest.raises(ServerError, match="loopback"):
        server.start()


def test_rejected_client_stops_kept_server(tmp_path, monkeypatch):
    wav = write_tone_wav(tmp_path / "tone.wav")
    stopped = []
    server = SimpleNamespace(transport=lambda: None, stop=lambda *, force: stopped.append(force))
    monkeypatch.setattr("crispasr_agent_transcriber.workflow._build_server",
                        lambda **_: (server, "http://example.invalid"))
    with pytest.raises(ServerError):
        run_transcription(wav, profile_name="english", manage_server=True,
                          model="local.gguf", keep_server=True)
    assert stopped == [True]


def test_cli_credentials_are_read_from_environment(monkeypatch, capsys):
    monkeypatch.setenv("CRISPASR_API_KEY", "fixture-from-environment")
    supplied = []
    def capture(*_args, **kwargs):
        supplied.append(kwargs["api_key"])
        raise ServerError("fixture stop")

    monkeypatch.setattr("crispasr_agent_transcriber.cli.run_transcription", capture)
    assert main(["fixture.wav", "--profile", "english", "--server-url", "https://localhost"]) == 2
    assert supplied == ["fixture-from-environment"]
    with pytest.raises(SystemExit):
        main(["--api-key", "fixture-from-argv"])
    assert "fixture-from-argv" not in capsys.readouterr().err
