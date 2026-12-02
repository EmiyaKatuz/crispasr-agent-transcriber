from __future__ import annotations

import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unicodedata
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from .errors import TranscriberError

BIN_DIR = Path(__file__).resolve().parents[2] / "bin"

CRISPASR_REPO = "CrispStrobe/CrispASR"
CRISPASR_RELEASES_API = f"https://api.github.com/repos/{CRISPASR_REPO}/releases"

EXE_NAME = "crispasr.exe" if sys.platform == "win32" else "crispasr"

_MAX_ARCHIVE_MEMBERS = 4096
_MAX_ARCHIVE_MEMBER_SIZE = 2 * 1024 * 1024 * 1024
_MAX_ARCHIVE_TOTAL_SIZE = 8 * 1024 * 1024 * 1024
_ARCHIVE_COPY_CHUNK_SIZE = 1024 * 1024


@dataclass
class CrispASRRelease:
    version: str
    download_url: str
    asset_name: str


def _platform_key() -> str:
    system = platform.system().lower()
    if system == "windows":
        return "windows"
    if system == "darwin":
        return "darwin"
    return "linux"


def _detect_cuda() -> bool:
    if shutil.which("nvidia-smi"):
        try:
            result = subprocess.run(
                ["nvidia-smi"],
                capture_output=True,
                text=True,
                timeout=10,
                shell=False,
            )
            if result.returncode == 0:
                return True
        except Exception:
            pass
    if os.environ.get("CUDA_PATH") or os.environ.get("CUDA_HOME"):
        return True
    path_lower = os.environ.get("PATH", "").lower()
    return any(
        seg in path_lower
        for seg in ("cuda\\v1", "cuda/v1", "cuda\\bin", "cuda/bin")
    )


def _detect_vulkan() -> bool:
    if shutil.which("vulkaninfo"):
        try:
            result = subprocess.run(
                ["vulkaninfo", "--summary"],
                capture_output=True,
                text=True,
                timeout=10,
                shell=False,
            )
            if result.returncode == 0:
                return True
        except Exception:
            pass
    return bool(os.environ.get("VULKAN_SDK"))



def _build_asset_candidates() -> list[str]:
    current_platform = _platform_key()

    if current_platform == "windows":
        variants: list[str] = []
        cuda = _detect_cuda()
        vulkan = _detect_vulkan()
        if cuda:
            variants.append("crispasr-windows-x86_64-cuda.zip")
        if vulkan and not cuda:
            variants.append("crispasr-windows-x86_64-vulkan.zip")
        variants.extend([
            "crispasr-windows-x86_64-cpu.zip",
            "crispasr-windows-x86_64-cpu-legacy.zip",
        ])
        return variants

    if current_platform == "linux":
        variants = []
        cuda = _detect_cuda()
        vulkan = _detect_vulkan()
        if cuda:
            variants.extend([
                "crispasr-linux-x86_64-cuda.tar.gz",
                "crispasr-linux-x86_64-cuda13.tar.gz",
            ])
        if vulkan and not cuda:
            variants.append("crispasr-linux-x86_64-vulkan.tar.gz")
        variants.extend([
            "crispasr-linux-x86_64-avx512.tar.gz",
            "crispasr-linux-x86_64.tar.gz",
        ])
        return variants

    if current_platform == "darwin":
        return ["crispasr-macos.tar.gz"]

    return []


def _fetch_json(url: str) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            return json.loads(response.read())
    except Exception as exc:
        raise TranscriberError(
            "Failed to fetch CrispASR release information.",
            code="crispasr_release_fetch_failed",
            details={"url": url, "error": str(exc)},
        ) from exc


def _resolve_asset(release: dict) -> CrispASRRelease | None:
    candidates = _build_asset_candidates()
    if not candidates:
        return None
    published = {a.get("name"): a for a in release.get("assets", [])}
    for name in candidates:
        asset = published.get(name)
        if asset is not None:
            return CrispASRRelease(
                version=release["tag_name"],
                download_url=asset["browser_download_url"],
                asset_name=name,
            )
    return None


def get_latest_release() -> CrispASRRelease:
    data = _fetch_json(f"{CRISPASR_RELEASES_API}/latest")
    release = _resolve_asset(data)
    if release is None:
        raise TranscriberError(
            "No pre-built CrispASR binary found for this platform.",
            code="crispasr_no_platform_binary",
            details={
                "platform": _platform_key(),
                "machine": platform.machine(),
                "candidates": _build_asset_candidates(),
            },
        )
    return release


def find_binary(*, bin_dir: Path | None = None) -> Path | None:
    bin_path = bin_dir or BIN_DIR
    local = bin_path / EXE_NAME
    if local.is_file():
        return local
    which = shutil.which(EXE_NAME)
    if which:
        return Path(which)
    return None


def _unsafe_archive(reason: str, *, entry: str | None = None) -> TranscriberError:
    details = {"reason": reason}
    if entry is not None:
        details["entry"] = entry
    return TranscriberError(
        "The CrispASR release archive failed safety validation.",
        code="crispasr_unsafe_archive",
        details=details,
    )


def _validated_archive_target(
    name: str,
    destination: Path,
    *,
    is_directory: bool,
    seen: dict[str, tuple[bool, str]],
) -> Path | None:
    normalized = name.replace("\\", "/")
    raw_parts = normalized.split("/")
    if (
        not name
        or "\x00" in name
        or PurePosixPath(normalized).is_absolute()
        or PureWindowsPath(name).drive
        or any(part == ".." for part in raw_parts)
    ):
        raise _unsafe_archive("member path escapes the install root", entry=name)

    parts = tuple(part for part in raw_parts if part not in ("", "."))
    if not parts:
        if is_directory:
            return None
        raise _unsafe_archive("member path is empty", entry=name)
    if any(":" in part for part in parts):
        raise _unsafe_archive("member path uses a platform-specific drive or stream", entry=name)
    if any(PureWindowsPath(part).is_reserved() for part in parts):
        raise _unsafe_archive("member path uses a reserved platform name", entry=name)

    canonical_parts = tuple(
        unicodedata.normalize("NFC", part).rstrip(" .").casefold() for part in parts
    )
    if any(not part for part in canonical_parts):
        raise _unsafe_archive("member path aliases an empty platform path", entry=name)
    canonical = "/".join(canonical_parts)
    if canonical in seen:
        raise _unsafe_archive("archive contains duplicate member paths", entry=name)
    seen[canonical] = (is_directory, name)

    root = destination.resolve(strict=False)
    target = destination.joinpath(*parts)
    if not target.resolve(strict=False).is_relative_to(root):
        raise _unsafe_archive("member path resolves outside the install root", entry=name)
    return target


def _validate_archive_hierarchy(seen: dict[str, tuple[bool, str]]) -> None:
    for canonical, (_, original_name) in seen.items():
        parts = canonical.split("/")
        for index in range(1, len(parts)):
            parent = seen.get("/".join(parts[:index]))
            if parent is not None and not parent[0]:
                raise _unsafe_archive(
                    "archive member is nested below a regular file",
                    entry=original_name,
                )


def _checked_archive_size(name: str, size: int, total_size: int) -> int:
    if size < 0 or size > _MAX_ARCHIVE_MEMBER_SIZE:
        raise _unsafe_archive("archive member exceeds the size limit", entry=name)
    total_size += size
    if total_size > _MAX_ARCHIVE_TOTAL_SIZE:
        raise _unsafe_archive("archive exceeds the total size limit", entry=name)
    return total_size


def _copy_archive_file(
    source,
    target: Path,
    *,
    expected_size: int,
    executable: bool,
    entry_name: str,
) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    copied = 0
    with target.open("xb") as output:
        while chunk := source.read(_ARCHIVE_COPY_CHUNK_SIZE):
            copied += len(chunk)
            if copied > expected_size or copied > _MAX_ARCHIVE_MEMBER_SIZE:
                raise _unsafe_archive(
                    "archive member expanded beyond its declared size",
                    entry=entry_name,
                )
            output.write(chunk)
    if copied != expected_size:
        raise _unsafe_archive(
            "archive member size does not match its declaration",
            entry=entry_name,
        )
    target.chmod(0o755 if executable else 0o644)


def _extract_tar_safely(archive_path: Path, destination: Path) -> None:
    with tarfile.open(archive_path, mode="r:*") as archive:
        members = archive.getmembers()
        if len(members) > _MAX_ARCHIVE_MEMBERS:
            raise _unsafe_archive("archive contains too many members")

        seen: dict[str, tuple[bool, str]] = {}
        validated: list[tuple[tarfile.TarInfo, Path]] = []
        total_size = 0
        for member in members:
            is_directory = member.isdir()
            if not is_directory and not member.isfile():
                raise _unsafe_archive(
                    "tar archives may contain only regular files and directories",
                    entry=member.name,
                )
            size = 0 if is_directory else member.size
            total_size = _checked_archive_size(member.name, size, total_size)
            target = _validated_archive_target(
                member.name,
                destination,
                is_directory=is_directory,
                seen=seen,
            )
            if target is not None:
                validated.append((member, target))
        _validate_archive_hierarchy(seen)

        destination.mkdir(parents=True, exist_ok=False)
        for member, target in validated:
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            source = archive.extractfile(member)
            if source is None:
                raise _unsafe_archive("tar member data is unavailable", entry=member.name)
            with source:
                _copy_archive_file(
                    source,
                    target,
                    expected_size=member.size,
                    executable=bool(member.mode & 0o111) or target.name == EXE_NAME,
                    entry_name=member.name,
                )

    for directory in (destination, *(path for path in destination.rglob("*") if path.is_dir())):
        directory.chmod(0o755)


def _extract_zip_safely(archive_path: Path, destination: Path) -> None:
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        if len(members) > _MAX_ARCHIVE_MEMBERS:
            raise _unsafe_archive("archive contains too many members")

        seen: dict[str, tuple[bool, str]] = {}
        validated: list[tuple[zipfile.ZipInfo, Path, bool]] = []
        total_size = 0
        for member in members:
            is_directory = member.is_dir()
            unix_mode = member.external_attr >> 16
            file_type = stat.S_IFMT(unix_mode)
            expected_type = stat.S_IFDIR if is_directory else stat.S_IFREG
            if file_type not in (0, expected_type):
                raise _unsafe_archive(
                    "zip archives may contain only regular files and directories",
                    entry=member.filename,
                )
            if member.flag_bits & 0x1:
                raise _unsafe_archive(
                    "encrypted archive members are not supported",
                    entry=member.filename,
                )
            size = 0 if is_directory else member.file_size
            total_size = _checked_archive_size(member.filename, size, total_size)
            target = _validated_archive_target(
                member.filename,
                destination,
                is_directory=is_directory,
                seen=seen,
            )
            if target is not None:
                validated.append((member, target, bool(unix_mode & 0o111)))
        _validate_archive_hierarchy(seen)

        destination.mkdir(parents=True, exist_ok=False)
        for member, target, executable in validated:
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            with archive.open(member, mode="r") as source:
                _copy_archive_file(
                    source,
                    target,
                    expected_size=member.file_size,
                    executable=executable or target.name == EXE_NAME,
                    entry_name=member.filename,
                )

    for directory in (destination, *(path for path in destination.rglob("*") if path.is_dir())):
        directory.chmod(0o755)


def _extract_archive_safely(archive_path: Path, destination: Path) -> None:
    if archive_path.name.endswith(".zip"):
        _extract_zip_safely(archive_path, destination)
    else:
        _extract_tar_safely(archive_path, destination)


def _install_staged_tree(source: Path, destination: Path) -> None:
    source_entries = list(source.rglob("*"))
    directories: list[tuple[Path, Path]] = []
    files: list[tuple[Path, Path]] = []
    destination_root = destination.resolve(strict=False)

    for source_path in source_entries:
        relative = source_path.relative_to(source)
        target = destination.joinpath(*relative.parts)
        source_mode = source_path.lstat().st_mode
        if stat.S_ISDIR(source_mode):
            if os.path.lexists(target) and not stat.S_ISDIR(target.lstat().st_mode):
                raise _unsafe_archive(
                    "install destination conflicts with an archive directory",
                    entry=relative.as_posix(),
                )
            directories.append((source_path, target))
            boundary = target.resolve(strict=False)
        elif stat.S_ISREG(source_mode):
            if os.path.lexists(target) and stat.S_ISDIR(target.lstat().st_mode):
                raise _unsafe_archive(
                    "install destination conflicts with an archive file",
                    entry=relative.as_posix(),
                )
            files.append((source_path, target))
            boundary = target.parent.resolve(strict=False)
        else:
            raise _unsafe_archive(
                "staged runtime contains a non-regular entry",
                entry=relative.as_posix(),
            )
        if not boundary.is_relative_to(destination_root):
            raise _unsafe_archive(
                "install destination resolves outside the runtime directory",
                entry=relative.as_posix(),
            )

    destination_existed = destination.exists()
    destination.mkdir(parents=True, exist_ok=True)
    if not destination_existed:
        destination.chmod(0o755)
    for _, target in sorted(directories, key=lambda item: len(item[1].parts)):
        target_existed = target.exists()
        target.mkdir(parents=True, exist_ok=True)
        if not target_existed:
            target.chmod(0o755)
    for source_path, target in files:
        if target.exists() and target.is_dir():
            raise _unsafe_archive(
                "install destination conflicts with an archive file",
                entry=target.relative_to(destination).as_posix(),
            )
        os.replace(source_path, target)


def _install_from_release(release: CrispASRRelease, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    ext = ".zip" if release.asset_name.endswith(".zip") else ".tar.gz"
    with tempfile.TemporaryDirectory(prefix="crispasr-download-") as staging_dir:
        tmp = Path(staging_dir) / f"archive{ext}"
        variant_label = "CPU"
        if "cuda" in release.asset_name:
            variant_label = "CUDA"
        elif "vulkan" in release.asset_name:
            variant_label = "Vulkan"
        print(
            f"Downloading CrispASR {release.version} "
            f"({release.asset_name}) [{variant_label}] ..."
        )
        urllib.request.urlretrieve(release.download_url, str(tmp))

        print(f"Extracting to {dest} ...")
        install_parent = dest.parent.resolve()
        with tempfile.TemporaryDirectory(
            prefix=".crispasr-install-",
            dir=install_parent,
        ) as install_dir:
            extracted = Path(install_dir) / "runtime"
            _extract_archive_safely(tmp, extracted)

            # Release archives commonly place the executable in a versioned subfolder.
            exe = extracted / EXE_NAME
            if not exe.is_file():
                candidates = [
                    candidate
                    for candidate in extracted.rglob(EXE_NAME)
                    if candidate.is_file()
                ]
                if len(candidates) == 1:
                    os.replace(candidates[0], exe)
            if not exe.is_file():
                raise TranscriberError(
                    "CrispASR binary was not found after extraction.",
                    code="crispasr_extraction_failed",
                )
            _install_staged_tree(extracted, dest)

    return dest / EXE_NAME


def install(*, bin_dir: Path | None = None) -> Path:
    release = get_latest_release()
    variant_label = "CPU"
    if "cuda" in release.asset_name:
        variant_label = "CUDA"
    elif "vulkan" in release.asset_name:
        variant_label = "Vulkan"
    print(f"Selected variant: {variant_label}")
    return _install_from_release(release, bin_dir or BIN_DIR)


def installed_version(*, bin_dir: Path | None = None) -> str | None:
    binary = find_binary(bin_dir=bin_dir)
    if binary is None:
        return None
    try:
        result = subprocess.run(
            [str(binary), "--version"],
            capture_output=True,
            text=True,
            shell=False,
            timeout=15,
        )
        if result.returncode == 0:
            return result.stdout.strip() or result.stderr.strip()[:60]
    except Exception:
        pass
    return "unknown"


def check_for_update(*, bin_dir: Path | None = None) -> CrispASRRelease | None:
    binary = find_binary(bin_dir=bin_dir)
    if binary is None:
        return None
    try:
        latest = get_latest_release()
    except TranscriberError:
        return None
    current = installed_version(bin_dir=bin_dir)
    if current and latest.version in (current, f"v{current}"):
        return None
    return latest


def update(*, bin_dir: Path | None = None) -> Path:
    return install(bin_dir=bin_dir)


def ensure_binary(
    *,
    bin_dir: Path | None = None,
    auto_install: bool = False,
) -> Path | None:
    binary = find_binary(bin_dir=bin_dir)
    if binary:
        return binary
    if not auto_install:
        return None
    return install(bin_dir=bin_dir)
