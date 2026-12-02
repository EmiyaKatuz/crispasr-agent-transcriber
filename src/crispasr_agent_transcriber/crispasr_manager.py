from __future__ import annotations

import hashlib
import hmac
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unicodedata
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from .errors import TranscriberError

BIN_DIR = Path(__file__).resolve().parents[2] / "bin"

CRISPASR_REPO = "CrispStrobe/CrispASR"
CRISPASR_RELEASES_API = f"https://api.github.com/repos/{CRISPASR_REPO}/releases"
CRISPASR_RELEASES_URL = f"https://github.com/{CRISPASR_REPO}/releases/download"

_RELEASE_VERSION_RE = re.compile(r"v?\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?\Z")
_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}\Z")
_TRUSTED_RELEASE_HOSTS = {
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}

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
    sha256: str | None = None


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


PACKAGED_RUNTIME_VERSION = "v0.8.55"
PACKAGED_RUNTIME_DIGESTS = {
    "crispasr-linux-x86_64-avx512.tar.gz": (
        "623f473069f40969bd27b07d96e1194c870cdd62bfd7e34ce5bcfb9f8140d085"
    ),
    "crispasr-linux-x86_64-cuda.tar.gz": (
        "e731f76acf13303a18c4dd9939b1c63f97700621fcc1c0741d03f971938b02e1"
    ),
    "crispasr-linux-x86_64-cuda13.tar.gz": (
        "22f7d3107dccb36d08f9950ae37801e78d3845dd9ec8493accfcc727ec685092"
    ),
    "crispasr-linux-x86_64-vulkan.tar.gz": (
        "383e09a387601016daf75024ccb9f891c55e4bb5c5c2c24d2549c0cb08726976"
    ),
    "crispasr-linux-x86_64.tar.gz": (
        "93fae68ebd8d22e705447ce01d4953003628ec6b42fddf446ea6892a9c6899ed"
    ),
    "crispasr-macos.tar.gz": (
        "b828cf1065ab1c4196b595ac04b5cf2f5bffe3edebaf629f0637d433407a1b18"
    ),
    "crispasr-windows-x86_64-cpu-legacy.zip": (
        "38da2792bb8afd36b7b0eea568bd33f36c42ee3d2736ff0334e06c36316d4527"
    ),
    "crispasr-windows-x86_64-cpu.zip": (
        "f3b9643b7874e66cd366cda81d37d101677f18ab6e3a3255ff65dae19a439740"
    ),
    "crispasr-windows-x86_64-cuda.zip": (
        "1ffe6eea9b1705f4585bd47fda83996a416e6918baac6f91bb2cd20350eb77a2"
    ),
    "crispasr-windows-x86_64-vulkan.zip": (
        "17c49ce37de0eedb8aa5077564fd29ec5f789c440057c3126cbe09bf7dd88c33"
    ),
}


def install_packaged_runtime(bin_dir: Path) -> Path:
    for name in _build_asset_candidates():
        if name in PACKAGED_RUNTIME_DIGESTS:
            tag = PACKAGED_RUNTIME_VERSION
            release = CrispASRRelease(tag, _release_download_url(tag, name), name,
                                      PACKAGED_RUNTIME_DIGESTS[name])
            return _install_from_release(release, bin_dir)
    raise TranscriberError(
        "No pinned runtime for this platform.", code="crispasr_no_platform_binary",
    )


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


def _validate_release_version(version: str) -> str:
    if not _RELEASE_VERSION_RE.fullmatch(version):
        raise TranscriberError(
            "CrispASR release versions must be exact semantic-version tags.",
            code="crispasr_release_version_invalid",
            details={"version": version},
        )
    return version


def _validate_sha256(sha256: str | None) -> str:
    if sha256 is None or not _SHA256_RE.fullmatch(sha256):
        raise TranscriberError(
            "CrispASR installation requires an independently obtained SHA-256 digest.",
            code="crispasr_checksum_required",
        )
    return sha256.lower()


def _release_download_url(version: str, asset_name: str) -> str:
    version = _validate_release_version(version)
    return (
        f"{CRISPASR_RELEASES_URL}/"
        f"{urllib.parse.quote(version, safe='')}/{urllib.parse.quote(asset_name, safe='')}"
    )


def _resolve_asset(
    release: dict,
    *,
    expected_sha256: str | None = None,
) -> CrispASRRelease | None:
    candidates = _build_asset_candidates()
    if not candidates:
        return None
    version = _validate_release_version(release["tag_name"])
    published = {a.get("name"): a for a in release.get("assets", [])}
    for name in candidates:
        asset = published.get(name)
        if asset is not None:
            return CrispASRRelease(
                version=version,
                download_url=_release_download_url(version, name),
                asset_name=name,
                sha256=expected_sha256,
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


def get_release(version: str, *, sha256: str) -> CrispASRRelease:
    version = _validate_release_version(version)
    sha256 = _validate_sha256(sha256)
    encoded_version = urllib.parse.quote(version, safe="")
    data = _fetch_json(f"{CRISPASR_RELEASES_API}/tags/{encoded_version}")
    if data.get("tag_name") != version:
        raise TranscriberError(
            "The CrispASR release response did not match the requested version.",
            code="crispasr_release_version_mismatch",
            details={"expected": version, "actual": data.get("tag_name")},
        )
    release = _resolve_asset(data, expected_sha256=sha256)
    if release is None:
        raise TranscriberError(
            "No pre-built CrispASR binary found for this platform.",
            code="crispasr_no_platform_binary",
            details={
                "version": version,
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


def _validate_download_origin(url: str) -> None:
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
        or parsed.hostname not in _TRUSTED_RELEASE_HOSTS
    ):
        raise TranscriberError(
            "CrispASR release download redirected to an untrusted origin.",
            code="crispasr_download_origin_invalid",
        )


def _download_verified_archive(release: CrispASRRelease, destination: Path) -> None:
    expected_sha256 = _validate_sha256(release.sha256)
    expected_url = _release_download_url(release.version, release.asset_name)
    if release.download_url != expected_url:
        raise TranscriberError(
            "CrispASR release download URL did not match the pinned release asset.",
            code="crispasr_download_origin_invalid",
        )
    _validate_download_origin(release.download_url)
    digest = hashlib.sha256()
    request = urllib.request.Request(
        release.download_url,
        headers={"User-Agent": "crispasr-agent-transcriber"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            _validate_download_origin(response.geturl())
            with destination.open("xb") as output:
                while chunk := response.read(1024 * 1024):
                    digest.update(chunk)
                    output.write(chunk)
    except TranscriberError:
        raise
    except Exception as exc:
        raise TranscriberError(
            "Failed to download the pinned CrispASR release.",
            code="crispasr_download_failed",
            details={"version": release.version, "asset": release.asset_name},
        ) from exc

    actual_sha256 = digest.hexdigest()
    if not hmac.compare_digest(actual_sha256, expected_sha256):
        destination.unlink(missing_ok=True)
        raise TranscriberError(
            "The CrispASR release archive failed SHA-256 verification.",
            code="crispasr_checksum_mismatch",
            details={"version": release.version, "asset": release.asset_name},
        )


def _install_from_release(release: CrispASRRelease, dest: Path) -> Path:
    _validate_release_version(release.version)
    _validate_sha256(release.sha256)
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
        _download_verified_archive(release, tmp)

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


def install(
    *,
    bin_dir: Path | None = None,
    version: str | None = None,
    sha256: str | None = None,
) -> Path:
    version = _validate_release_version(version or "")
    sha256 = _validate_sha256(sha256)
    release = get_release(version, sha256=sha256)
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


def update(
    *,
    bin_dir: Path | None = None,
    version: str | None = None,
    sha256: str | None = None,
) -> Path:
    return install(bin_dir=bin_dir, version=version, sha256=sha256)


def ensure_binary(
    *,
    bin_dir: Path | None = None,
    auto_install: bool = False,
    version: str | None = None,
    sha256: str | None = None,
) -> Path | None:
    binary = find_binary(bin_dir=bin_dir)
    if binary:
        return binary
    if not auto_install:
        return None
    return install(bin_dir=bin_dir, version=version, sha256=sha256)
