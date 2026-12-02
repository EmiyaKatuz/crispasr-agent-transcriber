from __future__ import annotations

import hashlib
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

TEST_SHA256 = "a" * 64


class FakeResponse:
    def __init__(self, payload, *, url="https://release-assets.githubusercontent.com/archive"):
        self.payload = io.BytesIO(payload)
        self.url = url

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.payload.close()

    def geturl(self):
        return self.url

    def read(self, size):
        return self.payload.read(size)


def make_archive(path, *, include_binary=True):
    name = f"release/{manager.EXE_NAME}" if include_binary else "release/README.md"
    data = b"synthetic-runtime"
    support_name = "release/runtime-support.dat"
    support_data = b"runtime-support"
    if path.suffix == ".zip":
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(name, data)
            archive.writestr(support_name, support_data)
    else:
        with tarfile.open(path, "w:gz") as archive:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
            support = tarfile.TarInfo(support_name)
            support.size = len(support_data)
            archive.addfile(support, io.BytesIO(support_data))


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

    def download(_release, destination):
        destination = Path(destination)
        downloaded.append(destination)
        assert destination.parent != shared
        assert destination.parent.parent == shared
        if manager.os.name == "posix":
            assert destination.parent.stat().st_mode & 0o077 == 0
        shutil.copyfile(source, destination)

    monkeypatch.setattr(manager, "_download_verified_archive", download)
    release = manager.CrispASRRelease(
        "v0.8.0",
        "https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.0/runtime",
        source.name,
        TEST_SHA256,
    )
    result = manager._install_from_release(release, tmp_path / "bin")
    assert result.read_bytes() == b"synthetic-runtime"
    assert (result.parent / "release" / "runtime-support.dat").read_bytes() == b"runtime-support"
    assert old_archive.read_bytes() == b"existing-user-file"
    assert not downloaded[0].parent.exists()


@pytest.mark.parametrize("failure", ["download", "extract", "missing_binary"])
def test_native_staging_is_cleaned_on_failure(tmp_path, monkeypatch, failure):
    source = tmp_path / "fixture.zip"
    make_archive(source, include_binary=failure != "missing_binary")
    downloads = []

    def download(_release, destination):
        downloads.append(Path(destination))
        shutil.copyfile(source, destination)
        if failure == "download":
            raise OSError("synthetic download failure")

    def fail_extract(*_args):
        raise OSError("synthetic extraction failure")

    monkeypatch.setattr(manager, "_download_verified_archive", download)
    if failure == "extract":
        monkeypatch.setattr(manager, "_extract_archive_safely", fail_extract)
    release = manager.CrispASRRelease(
        "v0.8.0",
        "https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.0/runtime.zip",
        "runtime.zip",
        TEST_SHA256,
    )
    expected = TranscriberError if failure == "missing_binary" else OSError
    with pytest.raises(expected):
        manager._install_from_release(release, tmp_path / "bin")
    assert not downloads[0].parent.exists()


def test_concurrent_native_installs_use_distinct_staging(tmp_path, monkeypatch):
    source = tmp_path / "fixture.zip"
    make_archive(source)
    barrier = threading.Barrier(2)
    downloads = []

    def download(_release, destination):
        destination = Path(destination)
        downloads.append(destination)
        shutil.copyfile(source, destination)
        barrier.wait(timeout=5)

    monkeypatch.setattr(manager, "_download_verified_archive", download)
    release = manager.CrispASRRelease(
        "v0.8.0",
        "https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.0/runtime.zip",
        "runtime.zip",
        TEST_SHA256,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(manager._install_from_release, release, tmp_path / str(i))
                   for i in range(2)]
        assert all(future.result().read_bytes() == b"synthetic-runtime" for future in futures)
    assert len({path.parent for path in downloads}) == 2
    assert all(not path.parent.exists() for path in downloads)


@pytest.mark.parametrize("entry", ["install", "update", "auto_install"])
def test_native_install_entrypoints_share_private_staging(tmp_path, monkeypatch, entry):
    source = tmp_path / "fixture.zip"
    make_archive(source)
    downloads = []

    def download(_release, destination):
        downloads.append(Path(destination))
        shutil.copyfile(source, destination)

    release = manager.CrispASRRelease(
        "v0.8.0",
        "https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.0/runtime.zip",
        "runtime.zip",
        TEST_SHA256,
    )
    monkeypatch.setattr(manager, "get_release", lambda version, sha256: release)
    monkeypatch.setattr(manager, "find_binary", lambda **kwargs: None)
    monkeypatch.setattr(manager, "_download_verified_archive", download)
    destination = tmp_path / "bin"
    if entry == "auto_install":
        result = manager.ensure_binary(
            bin_dir=destination,
            auto_install=True,
            version="v0.8.0",
            sha256=TEST_SHA256,
        )
    else:
        result = getattr(manager, entry)(
            bin_dir=destination,
            version="v0.8.0",
            sha256=TEST_SHA256,
        )
    assert result.read_bytes() == b"synthetic-runtime"
    assert downloads[0].parent.name.startswith("crispasr-download-")
    assert not downloads[0].parent.exists()


def _install_fixture(tmp_path, monkeypatch, archive):
    payload = archive.read_bytes()
    monkeypatch.setattr(
        manager.urllib.request, "urlopen", lambda *_args, **_kwargs: FakeResponse(payload),
    )
    release = manager.CrispASRRelease(
        "v0.8.0",
        f"https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.0/{archive.name}",
        archive.name,
        hashlib.sha256(payload).hexdigest(),
    )
    return manager._install_from_release(release, tmp_path / "bin")


@pytest.mark.parametrize(
    "entry_name",
    [
        "../escape",
        "/absolute",
        "C:/drive-escape",
        "..\\backslash-escape",
        "release/CON",
    ],
)
def test_native_tar_rejects_unsafe_paths_before_install(tmp_path, monkeypatch, entry_name):
    archive_path = tmp_path / "runtime.tar.gz"
    data = b"escape"
    with tarfile.open(archive_path, "w:gz") as archive:
        info = tarfile.TarInfo(entry_name)
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))

    destination = tmp_path / "bin"
    destination.mkdir()
    marker = destination / "existing"
    marker.write_bytes(b"preserved")
    with pytest.raises(TranscriberError) as error:
        _install_fixture(tmp_path, monkeypatch, archive_path)
    assert error.value.code == "crispasr_unsafe_archive"
    assert marker.read_bytes() == b"preserved"
    assert not (tmp_path / "escape").exists()


@pytest.mark.parametrize("member_type", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE])
def test_native_tar_rejects_links_and_special_entries(tmp_path, monkeypatch, member_type):
    archive_path = tmp_path / "runtime.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        info = tarfile.TarInfo("release/unsafe")
        info.type = member_type
        if member_type in (tarfile.SYMTYPE, tarfile.LNKTYPE):
            info.linkname = "../outside"
        archive.addfile(info)

    with pytest.raises(TranscriberError) as error:
        _install_fixture(tmp_path, monkeypatch, archive_path)
    assert error.value.code == "crispasr_unsafe_archive"
    assert not (tmp_path / "bin").exists()


def test_native_zip_rejects_symlink_entries(tmp_path, monkeypatch):
    archive_path = tmp_path / "runtime.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        info = zipfile.ZipInfo("release/unsafe")
        info.external_attr = ((0o120777) << 16) | 0x20
        archive.writestr(info, "../outside")

    with pytest.raises(TranscriberError) as error:
        _install_fixture(tmp_path, monkeypatch, archive_path)
    assert error.value.code == "crispasr_unsafe_archive"
    assert not (tmp_path / "bin").exists()


def test_native_archive_rejects_duplicates_before_install(tmp_path, monkeypatch):
    archive_path = tmp_path / "runtime.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        for data in (b"first", b"second"):
            info = tarfile.TarInfo(f"release/{manager.EXE_NAME}")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))

    with pytest.raises(TranscriberError) as error:
        _install_fixture(tmp_path, monkeypatch, archive_path)
    assert error.value.code == "crispasr_unsafe_archive"
    assert not (tmp_path / "bin").exists()


def test_native_archive_rejects_oversized_members(tmp_path, monkeypatch):
    archive_path = tmp_path / "runtime.tar.gz"
    data = b"oversized"
    with tarfile.open(archive_path, "w:gz") as archive:
        info = tarfile.TarInfo(f"release/{manager.EXE_NAME}")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    monkeypatch.setattr(manager, "_MAX_ARCHIVE_MEMBER_SIZE", len(data) - 1)

    with pytest.raises(TranscriberError) as error:
        _install_fixture(tmp_path, monkeypatch, archive_path)
    assert error.value.code == "crispasr_unsafe_archive"
    assert not (tmp_path / "bin").exists()


def test_checksum_mismatch_is_rejected_before_extraction(tmp_path, monkeypatch):
    payload = b"attacker-controlled archive"
    monkeypatch.setattr(
        manager.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse(payload),
    )
    archive = tmp_path / "archive.zip"
    release = manager.CrispASRRelease(
        "v0.8.0",
        "https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.0/runtime.zip",
        "runtime.zip",
        "0" * 64,
    )
    with pytest.raises(TranscriberError) as exc_info:
        manager._download_verified_archive(release, archive)
    assert exc_info.value.code == "crispasr_checksum_mismatch"
    assert not archive.exists()


def test_matching_checksum_preserves_verified_archive(tmp_path, monkeypatch):
    payload = b"authenticated archive"
    monkeypatch.setattr(
        manager.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse(payload),
    )
    archive = tmp_path / "archive.zip"
    release = manager.CrispASRRelease(
        "v0.8.0",
        "https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.0/runtime.zip",
        "runtime.zip",
        hashlib.sha256(payload).hexdigest(),
    )
    manager._download_verified_archive(release, archive)
    assert archive.read_bytes() == payload


def test_untrusted_redirect_is_rejected_before_writing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        manager.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse(b"archive", url="https://evil.invalid/runtime"),
    )
    archive = tmp_path / "archive.zip"
    release = manager.CrispASRRelease(
        "v0.8.0",
        "https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.0/runtime.zip",
        "runtime.zip",
        TEST_SHA256,
    )
    with pytest.raises(TranscriberError) as exc_info:
        manager._download_verified_archive(release, archive)
    assert exc_info.value.code == "crispasr_download_origin_invalid"
    assert not archive.exists()
