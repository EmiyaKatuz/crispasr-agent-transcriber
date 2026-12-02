from __future__ import annotations

from crispasr_agent_transcriber.cli import main

from .helpers import write_tone_wav


def test_managed_server_refuses_implicit_model_download(tmp_path, capsys) -> None:
    wav_path = write_tone_wav(tmp_path / "tone.wav")
    code = main([str(wav_path), "--profile", "english", "--manage-server"])
    captured = capsys.readouterr()
    assert code == 2
    assert "local model path" in captured.err
    assert "--allow-model-auto-download" in captured.err


def test_auto_profile_refuses_implicit_lid_model_download(tmp_path, capsys) -> None:
    wav_path = write_tone_wav(tmp_path / "tone.wav")
    code = main([str(wav_path), "--profile", "auto", "--server-url", "http://127.0.0.1:8080"])
    captured = capsys.readouterr()
    assert code == 2
    assert "LID" in captured.err or "lid" in captured.err.lower()
    assert "--lid-model" in captured.err



def test_list_models_flag(tmp_path, capsys) -> None:
    code = main(["--list-models", "--models-dir", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 0
    assert "english-q4" in captured.out
    assert "Recommended bundle ready: no" in captured.out


def test_download_models_flag(monkeypatch, tmp_path, capsys) -> None:
    calls = []

    def fake_download_models(model_ids=None, *, models_dir="models", overwrite=False):
        calls.append((model_ids, models_dir, overwrite))
        return {
            "models_dir": models_dir,
            "results": [
                {
                    "id": "english-q4",
                    "path": str(tmp_path / "cohere-transcribe-q4_k.gguf"),
                    "downloaded": True,
                }
            ],
            "ready": False,
        }

    monkeypatch.setattr("crispasr_agent_transcriber.cli.download_models", fake_download_models)
    code = main(
        [
            "--download-models",
            "--models-dir",
            str(tmp_path),
            "--model-id",
            "english-q4",
            "--overwrite-models",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "downloaded: english-q4" in captured.out
    assert calls == [(["english-q4"], str(tmp_path), True)]


def test_install_crispasr_flag(monkeypatch, capsys) -> None:
    calls = []

    def fake_install(*, bin_dir=None, version=None, sha256=None):
        calls.append((bin_dir, version, sha256))
        from pathlib import Path
        return Path("/fake/crispasr.exe")

    monkeypatch.setattr(
        "crispasr_agent_transcriber.crispasr_manager.install",
        fake_install,
    )
    code = main(
        [
            "--install-crispasr",
            "--crispasr-version",
            "v0.8.0",
            "--crispasr-sha256",
            "a" * 64,
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "CrispASR installed" in captured.out
    assert len(calls) == 1
    assert calls[0][1:] == ("v0.8.0", "a" * 64)


def test_crispasr_status_not_installed(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        "crispasr_agent_transcriber.cli.find_binary",
        lambda **kw: None,
    )
    code = main(["--crispasr-status"])
    captured = capsys.readouterr()
    assert code == 0
    assert "not installed" in captured.out


def test_crispasr_status_installed(monkeypatch, capsys, tmp_path) -> None:
    exe = tmp_path / "crispasr.exe"
    exe.write_bytes(b"fake")

    monkeypatch.setattr(
        "crispasr_agent_transcriber.cli.find_binary",
        lambda **kw: exe,
    )
    monkeypatch.setattr(
        "crispasr_agent_transcriber.cli.check_for_update",
        lambda **kw: None,
    )
    monkeypatch.setattr(
        "crispasr_agent_transcriber.crispasr_manager.installed_version",
        lambda **kw: "v0.8.0",
    )
    code = main(["--crispasr-status", "--crispasr-bin-dir", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 0
    assert "Up to date" in captured.out


def test_update_crispasr_flag(monkeypatch, capsys) -> None:
    calls = []

    def fake_update(*, bin_dir=None, version=None, sha256=None):
        calls.append((bin_dir, version, sha256))
        from pathlib import Path
        return Path("/fake/new-crispasr.exe")

    monkeypatch.setattr(
        "crispasr_agent_transcriber.crispasr_manager.update",
        fake_update,
    )
    code = main(
        [
            "--update-crispasr",
            "--crispasr-version",
            "v0.8.0",
            "--crispasr-sha256",
            "a" * 64,
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "CrispASR updated" in captured.out
    assert len(calls) == 1
    assert calls[0][1:] == ("v0.8.0", "a" * 64)
