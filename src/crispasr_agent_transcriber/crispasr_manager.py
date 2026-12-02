from __future__ import annotations

import hashlib
import hmac
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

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
    dest.mkdir(parents=True, exist_ok=True)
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
        shutil.unpack_archive(str(tmp), str(dest))

        # For tar.gz, the binary is typically inside a subfolder
        exe = dest / EXE_NAME
        if not exe.is_file():
            for candidate in dest.rglob(EXE_NAME):
                shutil.move(str(candidate), str(exe))
                break

    if not (dest / EXE_NAME).is_file():
        raise TranscriberError(
            "CrispASR binary was not found after extraction.",
            code="crispasr_extraction_failed",
        )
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
