from __future__ import annotations

import io
import shutil
import tarfile
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from crispasr_agent_transcriber import crispasr_manager as manager
from crispasr_agent_transcriber.errors import TranscriberError
from crispasr_agent_transcriber.profiles import ENGLISH_PROFILE
from crispasr_agent_transcriber.server_manager import ManagedCrispASRServer


def make_archive(path, *, include_binary=True):
    name = f"release/{manager.EXE_NAME}" if include_binary else "release/README.md"
    data = b"synthetic-runtime"
    if path.suffix == ".zip":
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(name, data)
    else:
        with tarfile.open(path, "w:gz") as archive:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


@pytest.mark.parametrize("extension", [".zip", ".tar.gz"])
def test_native_archive_is_private_and_old_shared_file_is_preserved(
    tmp_path, monkeypatch, extension,
):
    shared = tmp_path / "shared"
    shared.mkdir()
    monkeypatch.setattr(manager.tempfile, "gettempdir", lambda: str(shared))
    old_archive = shared / f"crispasr-download{extension}"
    old_archive.write_bytes(b"existing-user-file")
    source = tmp_path / f"fixture{extension}"
    make_archive(source)
    downloaded = []

    def download(_url, destination):
        destination = Path(destination)
        downloaded.append(destination)
        assert destination.parent != shared
        assert destination.parent.parent == shared
        if manager.os.name == "posix":
            assert destination.parent.stat().st_mode & 0o077 == 0
        shutil.copyfile(source, destination)

    monkeypatch.setattr(manager.urllib.request, "urlretrieve", download)
    release = manager.CrispASRRelease("test", "https://example.invalid/runtime", source.name)
    result = manager._install_from_release(release, tmp_path / "bin")
    assert result.read_bytes() == b"synthetic-runtime"
    assert old_archive.read_bytes() == b"existing-user-file"
    assert not downloaded[0].parent.exists()


@pytest.mark.parametrize("failure", ["download", "extract", "missing_binary"])
def test_native_staging_is_cleaned_on_failure(tmp_path, monkeypatch, failure):
    source = tmp_path / "fixture.zip"
    make_archive(source, include_binary=failure != "missing_binary")
    downloads = []

    def download(_url, destination):
        downloads.append(Path(destination))
        shutil.copyfile(source, destination)
        if failure == "download":
            raise OSError("synthetic download failure")

    def fail_extract(*_args):
        raise OSError("synthetic extraction failure")

    monkeypatch.setattr(manager.urllib.request, "urlretrieve", download)
    if failure == "extract":
        monkeypatch.setattr(manager.shutil, "unpack_archive", fail_extract)
    release = manager.CrispASRRelease("test", "https://example.invalid/runtime", "runtime.zip")
    expected = TranscriberError if failure == "missing_binary" else OSError
    with pytest.raises(expected):
        manager._install_from_release(release, tmp_path / "bin")
    assert not downloads[0].parent.exists()


def test_concurrent_native_installs_use_distinct_staging(tmp_path, monkeypatch):
    source = tmp_path / "fixture.zip"
    make_archive(source)
    barrier = threading.Barrier(2)
    downloads = []

    def download(_url, destination):
        destination = Path(destination)
        downloads.append(destination)
        shutil.copyfile(source, destination)
        barrier.wait(timeout=5)

    monkeypatch.setattr(manager.urllib.request, "urlretrieve", download)
    release = manager.CrispASRRelease("test", "https://example.invalid/runtime", "runtime.zip")
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(manager._install_from_release, release, tmp_path / str(i))
                   for i in range(2)]
        assert all(future.result().read_bytes() == b"synthetic-runtime" for future in futures)
    assert len({path.parent for path in downloads}) == 2
    assert all(not path.parent.exists() for path in downloads)


@pytest.mark.parametrize("entry", ["install", "update", "auto_install", "managed"])
def test_native_install_entrypoints_share_private_staging(tmp_path, monkeypatch, entry):
    source = tmp_path / "fixture.zip"
    make_archive(source)
    downloads = []

    def download(_url, destination):
        downloads.append(Path(destination))
        shutil.copyfile(source, destination)

    release = manager.CrispASRRelease("test", "https://example.invalid/runtime", "runtime.zip")
    monkeypatch.setattr(manager, "get_latest_release", lambda: release)
    monkeypatch.setattr(manager, "find_binary", lambda **kwargs: None)
    monkeypatch.setattr("crispasr_agent_transcriber.server_manager.find_binary", lambda **kw: None)
    monkeypatch.setattr(manager.urllib.request, "urlretrieve", download)
    destination = tmp_path / "bin"
    if entry == "managed":
        server = ManagedCrispASRServer.with_auto_install(
            ENGLISH_PROFILE, bin_dir=str(destination), model="local.gguf",
        )
        result = Path(server.crispasr_bin)
    elif entry == "auto_install":
        result = manager.ensure_binary(bin_dir=destination, auto_install=True)
    else:
        result = getattr(manager, entry)(bin_dir=destination)
    assert result.read_bytes() == b"synthetic-runtime"
    assert downloads[0].parent.name.startswith("crispasr-download-")
    assert not downloads[0].parent.exists()
