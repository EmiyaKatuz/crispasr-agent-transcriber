from __future__ import annotations

from crispasr_agent_transcriber.server_manager import ManagedCrispASRServer
from crispasr_agent_transcriber.workflow import _build_server, _select_model_for_profile


def test_auto_routing_selects_profile_specific_model() -> None:
    options = {
        "model": None,
        "english_model": "models/cohere-transcribe-q4_k.gguf",
        "chinese_model": "models/qwen3-asr-1.7b-q4_k.gguf",
    }

    assert (
        _select_model_for_profile(profile_name="english", **options)
        == "models/cohere-transcribe-q4_k.gguf"
    )
    assert (
        _select_model_for_profile(profile_name="chinese", **options)
        == "models/qwen3-asr-1.7b-q4_k.gguf"
    )


def test_model_override_takes_precedence() -> None:
    assert (
        _select_model_for_profile(
            profile_name="chinese",
            model="models/custom.gguf",
            english_model="models/english.gguf",
            chinese_model="models/chinese.gguf",
        )
        == "models/custom.gguf"
    )


def test_build_server_forwards_configured_binary(monkeypatch) -> None:
    captured = {}

    class FakeServer:
        def start(self):
            return "http://127.0.0.1:8080"

    def fake_with_auto_install(**kwargs):
        captured.update(kwargs)
        return FakeServer()

    monkeypatch.setattr(
        ManagedCrispASRServer,
        "with_auto_install",
        fake_with_auto_install,
    )
    server, url = _build_server(
        profile=object(),
        crispasr_bin="/trusted/bin/crispasr",
        model="models/local.gguf",
        host="127.0.0.1",
        port=8080,
        keep_server=False,
    )
    assert isinstance(server, FakeServer)
    assert url == "http://127.0.0.1:8080"
    assert captured["crispasr_bin"] == "/trusted/bin/crispasr"
