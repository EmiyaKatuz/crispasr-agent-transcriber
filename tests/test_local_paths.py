from __future__ import annotations

import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest
from crispasr_mcp import tools

from crispasr_agent_transcriber import local_paths
from crispasr_agent_transcriber.errors import PathValidationError, TranscriberError
from crispasr_agent_transcriber.language import run_cli_lid
from crispasr_agent_transcriber.media import validate_local_file
from crispasr_agent_transcriber.models import list_model_options
from crispasr_agent_transcriber.video_understanding import _write_json, run_video_understanding
from crispasr_agent_transcriber.workflow import run_transcription

from .helpers import write_tone_wav


@pytest.mark.parametrize("value", [
    r"\\server\share\file.wav", "//server/share/file.wav",
    r"\\?\UNC\server\share\file.wav", r"\\.\UNC\server\share\file.wav",
    r"\??\UNC\server\share\file.wav", r"\\?\GLOBALROOT\Device\Mup\server\file",
    "file://server/share/file.wav", "https://example.invalid/file.wav", "bad\x00path",
])
def test_remote_spelling_rejected_before_filesystem_access(value, monkeypatch):
    def unexpected(*_args, **_kwargs):
        pytest.fail("Remote spelling must be rejected before filesystem access")

    with monkeypatch.context() as patch:
        patch.setattr(local_paths.os, "lstat", unexpected)
        patch.setattr(local_paths, "_drive_type", unexpected)
        patch.setattr(Path, "resolve", unexpected)
        with pytest.raises(PathValidationError):
            local_paths.resolve_local_path(value)


def test_mapped_network_drive_rejected_before_stat(monkeypatch):
    def unexpected(*_args):
        pytest.fail("Mapped network drive must be rejected before stat")

    with monkeypatch.context() as patch:
        patch.setattr(local_paths, "_drive_type", lambda root: 4)
        patch.setattr(local_paths.os, "lstat", unexpected)
        with pytest.raises(PathValidationError):
            local_paths._windows_local_path(r"Z:\media\test.wav", strict=False)


@pytest.mark.parametrize("tag", [stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT])
def test_network_reparse_target_is_not_followed(monkeypatch, tag):
    calls = []

    def lstat(path):
        calls.append(path)
        assert path == r"\\?\C:\jump"
        return SimpleNamespace(st_file_attributes=0x400, st_reparse_tag=tag)

    with monkeypatch.context() as patch:
        patch.setattr(local_paths, "_WINDOWS", True)
        patch.setattr(local_paths, "_drive_type", lambda root: 3)
        patch.setattr(local_paths.os, "lstat", lstat)
        patch.setattr(local_paths.os, "readlink", lambda path: r"\\?\UNC\host\share")
        with pytest.raises(PathValidationError):
            local_paths._windows_local_path(r"C:\jump\file.wav", strict=True)
    assert len(calls) == 1


def test_local_unicode_relative_and_missing_output_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "本地 文件"
    folder.mkdir()
    file = write_tone_wav(folder / "声音.wav")
    assert validate_local_file(Path("本地 文件") / "声音.wav") == file
    assert local_paths.resolve_local_path("new/output") == tmp_path / "new" / "output"


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_actual_local_junction_and_extended_path(tmp_path):
    import _winapi

    target = tmp_path / "target"
    target.mkdir()
    file = write_tone_wav(target / "sound.wav")
    link = tmp_path / "junction"
    _winapi.CreateJunction(str(target), str(link))
    assert validate_local_file(link / "sound.wav") == file
    assert validate_local_file("\\\\?\\" + str(file)) == file


@pytest.mark.skipif(os.name != "nt", reason="Windows long paths")
def test_long_local_paths(tmp_path):
    folder = Path("\\\\?\\" + str(tmp_path))
    for _ in range(4):
        folder /= "a" * 80
    folder.mkdir(parents=True)
    file = folder / "local.wav"
    write_tone_wav(file)
    assert validate_local_file(file).read_bytes().startswith(b"RIFF")


def test_unknown_reparse_point_is_rejected(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(local_paths, "_drive_type", lambda root: 3)
        patch.setattr(local_paths.os, "lstat", lambda p: SimpleNamespace(
            st_file_attributes=0x400, st_reparse_tag=0x90000000,
        ))
        with pytest.raises(PathValidationError, match="reparse"):
            local_paths._windows_local_path(r"C:\provider\file", strict=True)


@pytest.mark.parametrize("entry", ["media", "models", "folder", "output", "video", "json", "lid"])
def test_all_path_consumers_reject_unc(tmp_path, entry):
    remote = r"\\untrusted.invalid\share\file"
    wav = write_tone_wav(tmp_path / "tone.wav")
    if entry == "folder":
        result = tools.transcribe_folder(remote)
        assert result["ok"] is False
        assert result["error"]["code"] == "invalid_local_path"
        return
    with pytest.raises(TranscriberError):
        if entry == "media":
            validate_local_file(remote)
        elif entry == "models":
            list_model_options(remote)
        elif entry == "output":
            run_transcription(wav, profile_name="english", out_dir=remote)
        elif entry == "video":
            run_video_understanding(wav, profile_name="english", out_dir=remote)
        elif entry == "json":
            _write_json(Path(remote), {})
        elif entry == "lid":
            run_cli_lid(wav, lid_model=remote)
