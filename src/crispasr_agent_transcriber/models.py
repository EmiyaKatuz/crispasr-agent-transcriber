from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
import urllib.error
import urllib.request
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from .errors import PathValidationError, TranscriberError
from .local_paths import resolve_local_path

ModelRole = Literal["english", "chinese", "lid"]

MODEL_MANIFEST = "model-manifest.json"
HUGGING_FACE_BASE = "https://huggingface.co"


@dataclass(frozen=True)
class ModelSpec:
    id: str
    role: ModelRole
    purpose: str
    repo: str
    filename: str
    quantization: str
    recommended: bool
    description: str
    revision: str
    sha256: str
    size_bytes: int

    @property
    def source_url(self) -> str:
        return f"{HUGGING_FACE_BASE}/{self.repo}"

    @property
    def download_url(self) -> str:
        return f"{self.source_url}/resolve/{self.revision}/{self.filename}"

    def to_dict(self, *, models_dir: Path | None = None) -> dict:
        data = asdict(self)
        data["source_url"] = self.source_url
        data["download_url"] = self.download_url
        if models_dir is not None:
            path = models_dir / self.filename
            data["path"] = str(path)
            data["installed"] = _regular_model_path(path)
        return data


MODEL_CATALOG: tuple[ModelSpec, ...] = (
    ModelSpec(
        id="english-q4",
        role="english",
        purpose="English transcription",
        repo="cstr/cohere-transcribe-03-2026-GGUF",
        filename="cohere-transcribe-q4_k.gguf",
        revision="4e98a8c31c95a92d651e60e3bfae4fe29fc6e026",
        sha256="116f4c4f7ff1b03997100d3a097e13fecd84350555b9979867b241cd6803e4f5",
        size_bytes=1289178240,
        quantization="q4_k",
        recommended=True,
        description="Default English model with lower disk and memory use.",
    ),
    ModelSpec(
        id="english-q5-0",
        role="english",
        purpose="English transcription",
        repo="cstr/cohere-transcribe-03-2026-GGUF",
        filename="cohere-transcribe-q5_0.gguf",
        revision="4e98a8c31c95a92d651e60e3bfae4fe29fc6e026",
        sha256="0ee052d15d7f7cbc6831c8816d64880347bd99289600aaaac1e33abf21d9deb6",
        size_bytes=1738723200,
        quantization="q5_0",
        recommended=False,
        description="Higher quality English option than q4_k.",
    ),
    ModelSpec(
        id="english-q5-1",
        role="english",
        purpose="English transcription",
        repo="cstr/cohere-transcribe-03-2026-GGUF",
        filename="cohere-transcribe-q5_1.gguf",
        revision="4e98a8c31c95a92d651e60e3bfae4fe29fc6e026",
        sha256="8c16a55f62e65c47473b01affc965e7bcc7c9f33bbccced1a391b7d41e129753",
        size_bytes=1852903296,
        quantization="q5_1",
        recommended=False,
        description="Alternate q5 English quantization.",
    ),
    ModelSpec(
        id="english-q6",
        role="english",
        purpose="English transcription",
        repo="cstr/cohere-transcribe-03-2026-GGUF",
        filename="cohere-transcribe-q6_k.gguf",
        revision="4e98a8c31c95a92d651e60e3bfae4fe29fc6e026",
        sha256="36ba543ce576587aae88817351cfe122d1ad9e9cfcb5e11d1509ce26095e939d",
        size_bytes=1981355904,
        quantization="q6_k",
        recommended=False,
        description="Larger English model for quality-focused local use.",
    ),
    ModelSpec(
        id="english-q8",
        role="english",
        purpose="English transcription",
        repo="cstr/cohere-transcribe-03-2026-GGUF",
        filename="cohere-transcribe-q8_0.gguf",
        revision="4e98a8c31c95a92d651e60e3bfae4fe29fc6e026",
        sha256="e725a5ec9b5b9c0b7aba07b071753cae9b39ec3fbaf9f6a622c6810d5a11e3f4",
        size_bytes=2423803776,
        quantization="q8_0",
        recommended=False,
        description="Large English model with less quantization.",
    ),
    ModelSpec(
        id="english-f16",
        role="english",
        purpose="English transcription",
        repo="cstr/cohere-transcribe-03-2026-GGUF",
        filename="cohere-transcribe.gguf",
        revision="4e98a8c31c95a92d651e60e3bfae4fe29fc6e026",
        sha256="f38225c97dd8185823167cd5107370cda4bf7f77e5042cae7e254f1e6dabced4",
        size_bytes=4136505120,
        quantization="f16",
        recommended=False,
        description="Largest English option from the upstream GGUF repo.",
    ),
    ModelSpec(
        id="chinese-q4",
        role="chinese",
        purpose="Chinese transcription",
        repo="cstr/qwen3-asr-1.7b-GGUF",
        filename="qwen3-asr-1.7b-q4_k.gguf",
        revision="674df5d44b50a63e7102a18895ed20e3f91de301",
        sha256="ec197cef7ccc589fdcae1becc3f4a3de119d0a41e790b898b519b1a048dad8d4",
        size_bytes=1490915200,
        quantization="q4_k",
        recommended=True,
        description="Default Chinese model with practical disk and memory use.",
    ),
    ModelSpec(
        id="chinese-q8",
        role="chinese",
        purpose="Chinese transcription",
        repo="cstr/qwen3-asr-1.7b-GGUF",
        filename="qwen3-asr-1.7b-q8_0.gguf",
        revision="674df5d44b50a63e7102a18895ed20e3f91de301",
        sha256="9851ab996591a2d0cb0efb216002764b509c86bd40c95e613d7b65b8e69c8a6e",
        size_bytes=2506723200,
        quantization="q8_0",
        recommended=False,
        description="Larger Chinese model with less quantization.",
    ),
    ModelSpec(
        id="chinese-f16",
        role="chinese",
        purpose="Chinese transcription",
        repo="cstr/qwen3-asr-1.7b-GGUF",
        filename="qwen3-asr-1.7b-f16.gguf",
        revision="674df5d44b50a63e7102a18895ed20e3f91de301",
        sha256="ac6c58f9cb0f2bb22290319cde01b0e25a2c1f1ee69aa2f1a9265f29a8bfc9d7",
        size_bytes=4704800576,
        quantization="f16",
        recommended=False,
        description="Largest Chinese option from the upstream GGUF repo.",
    ),
    ModelSpec(
        id="lid-q2",
        role="lid",
        purpose="English/Chinese language detection",
        repo="cstr/firered-lid-GGUF",
        filename="firered-lid-q2_k.gguf",
        revision="417001762e0c60dc6b0fc5afcb6b28badb9a1b45",
        sha256="090274b59a2132450fe28a1ba725e4b1f4a099c4eca0ae1e73fcd51b9a4575d6",
        size_bytes=366864704,
        quantization="q2_k",
        recommended=False,
        description="Smallest local language-detection option.",
    ),
    ModelSpec(
        id="lid-q4",
        role="lid",
        purpose="English/Chinese language detection",
        repo="cstr/firered-lid-GGUF",
        filename="firered-lid-q4_k.gguf",
        revision="417001762e0c60dc6b0fc5afcb6b28badb9a1b45",
        sha256="f83eee40c5c00c5de4cca52c91a60c3fcf8608851d44ef0e841fdb2e569770c2",
        size_bytes=569688704,
        quantization="q4_k",
        recommended=True,
        description="Default local language-detection model.",
    ),
    ModelSpec(
        id="lid-q8",
        role="lid",
        purpose="English/Chinese language detection",
        repo="cstr/firered-lid-GGUF",
        filename="firered-lid-q8_0.gguf",
        revision="417001762e0c60dc6b0fc5afcb6b28badb9a1b45",
        sha256="416d3e431e6e20bd78e78e545ad6b91fe40d254ac66190d36a4d9127e66aebdb",
        size_bytes=1002769024,
        quantization="q8_0",
        recommended=False,
        description="Larger language-detection option with less quantization.",
    ),
    ModelSpec(
        id="lid-f16",
        role="lid",
        purpose="English/Chinese language detection",
        repo="cstr/firered-lid-GGUF",
        filename="firered-lid-f16.gguf",
        revision="417001762e0c60dc6b0fc5afcb6b28badb9a1b45",
        sha256="f441cf09eb8fa1dc0657ca81aee36572636656e6077375058ce807496566ca7f",
        size_bytes=1814794560,
        quantization="f16",
        recommended=False,
        description="Largest language-detection option from the upstream GGUF repo.",
    ),
)


def _reject_urlish_path(value: str | Path) -> None:
    raw = str(value)
    lowered = raw.lower()
    if "\x00" in raw:
        raise TranscriberError(
            "Model directory contains an invalid NUL byte.",
            code="invalid_model_dir",
        )
    if "://" in raw or lowered.startswith(("http:", "https:", "ftp:", "s3:", "gs:", "file:")):
        raise TranscriberError(
            "Only local filesystem paths are accepted for model storage.",
            code="invalid_model_dir",
            details={"path": raw},
        )


def resolve_models_dir(models_dir: str | Path = "models") -> Path:
    _reject_urlish_path(models_dir)
    try:
        resolved = resolve_local_path(models_dir)
    except PathValidationError as exc:
        raise TranscriberError(str(exc), code="invalid_model_dir") from exc
    if resolved == Path(resolved.anchor) or resolved == Path.home().resolve():
        raise TranscriberError(
            "Refusing to use a filesystem root or home directory as the model directory.",
            code="unsafe_model_dir",
            details={"path": str(resolved)},
        )
    return resolved


def get_model_spec(model_id: str) -> ModelSpec:
    normalized = model_id.strip().lower()
    for model in MODEL_CATALOG:
        if normalized in {model.id, model.filename.lower()}:
            return model
    raise TranscriberError(
        "Unknown CrispASR model id.",
        code="unknown_model",
        details={"model_id": model_id, "known_ids": [model.id for model in MODEL_CATALOG]},
    )


def recommended_model_ids() -> list[str]:
    return [model.id for model in MODEL_CATALOG if model.recommended]


def list_model_options(models_dir: str | Path = "models") -> dict:
    resolved = resolve_models_dir(models_dir)
    models = [model.to_dict(models_dir=resolved) for model in MODEL_CATALOG]
    recommended = [model for model in models if model["recommended"]]
    return {
        "models_dir": str(resolved),
        "models": models,
        "recommended_model_ids": recommended_model_ids(),
        "recommended_paths": {
            model["role"]: model["path"] for model in recommended
        },
        "ready": all(model["installed"] for model in recommended),
        "missing_recommended": [model for model in recommended if not model["installed"]],
    }


def resolve_recommended_model_paths(models_dir: str | Path = "models") -> dict:
    options = list_model_options(models_dir)
    return {
        "models_dir": options["models_dir"],
        "ready": options["ready"],
        "english_model": options["recommended_paths"].get("english"),
        "chinese_model": options["recommended_paths"].get("chinese"),
        "lid_model": options["recommended_paths"].get("lid"),
        "missing_recommended": options["missing_recommended"],
    }


def _is_regular(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _regular_model_path(path: Path) -> bool:
    try:
        return _is_regular(path.lstat())
    except FileNotFoundError:
        return False


@contextmanager
def _model_directory(path: Path):
    """Anchor child operations to the selected directory for the whole installation."""
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            yield Path("."), fd
        finally:
            os.close(fd)
        return

    # Windows has no dir_fd operations. Deny directory deletion/rename until commit.
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_dir = kernel.CreateFileW
    open_dir.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    open_dir.restype = wintypes.HANDLE
    handle = open_dir(str(path), 0x80, 3, None, 3, 0x02200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise TranscriberError("Unsafe model directory.", code="invalid_model_dir")
        yield path, None
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def _existing_file(path: Path, directory_fd: int | None):
    try:
        info = os.stat(path, follow_symlinks=False, dir_fd=directory_fd)
    except FileNotFoundError:
        return None
    if not _is_regular(info):
        raise TranscriberError("Model storage requires regular files.", code="unsafe_model_path")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags | getattr(os, "O_BINARY", 0), dir_fd=directory_fd)
    if not os.path.samestat(info, os.fstat(fd)):
        os.close(fd)
        raise TranscriberError("Model storage changed during access.", code="unsafe_model_path")
    return os.fdopen(fd, "rb")


@contextmanager
def _atomic_file(path: Path, directory_fd: int | None):
    partial = path.with_name("." + path.name + "." + secrets.token_hex(16) + ".part")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    fd = os.open(partial, flags, 0o600, dir_fd=directory_fd)
    try:
        with os.fdopen(fd, "wb") as output:
            yield output
        os.replace(partial, path, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(partial, dir_fd=directory_fd)


def _write_manifest(path: Path, directory_fd: int | None, entry: dict) -> None:
    records = {}
    existing = _existing_file(path, directory_fd)
    if existing is not None:
        with existing, suppress(KeyError, ValueError, TypeError):
            records = {v["id"]: v for v in json.load(existing)["models"]}
    if all(records.get(entry["id"], {}).get(k) == v for k, v in entry.items()):
        return
    records[entry["id"]] = entry
    manifest = {
        "updated_at": datetime.now(UTC).isoformat(),
        "models": [records[k] for k in sorted(records)],
    }
    with _atomic_file(path, directory_fd) as output:
        output.write(json.dumps(manifest, indent=2).encode("utf-8"))


def _verify_model(stream, spec: ModelSpec, output=None) -> None:
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(1024 * 1024):
        size += len(chunk)
        if size > spec.size_bytes:
            break
        digest.update(chunk)
        if output is not None:
            output.write(chunk)
    if size != spec.size_bytes or digest.hexdigest() != spec.sha256:
        raise TranscriberError(
            "Model size or SHA-256 differs from the catalog.",
            code="model_integrity_error",
            details={"model_id": spec.id},
        )


def download_model(
    model_id: str,
    *,
    models_dir: str | Path = "models",
    overwrite: bool = False,
    timeout_seconds: int = 60,
) -> dict:
    spec = get_model_spec(model_id)
    resolved = resolve_models_dir(models_dir)
    resolved.mkdir(parents=True, exist_ok=True)
    entry = {
        "id": spec.id,
        "role": spec.role,
        "filename": spec.filename,
        "path": str(resolved / spec.filename),
        "source_url": spec.source_url,
        "download_url": spec.download_url,
        "sha256": spec.sha256,
        "size_bytes": spec.size_bytes,
    }
    try:
        with _model_directory(resolved) as (root, directory_fd):
            destination = root / spec.filename
            existing = _existing_file(destination, directory_fd)
            if existing is not None:
                with existing:
                    if not overwrite:
                        _verify_model(existing, spec)
                        _write_manifest(root / MODEL_MANIFEST, directory_fd, entry)
                        return {
                            **entry,
                            "downloaded": False,
                            "skipped": True,
                            "reason": "already_exists",
                        }
            request = urllib.request.Request(
                spec.download_url, headers={"User-Agent": "crispasr-agent-transcriber"}
            )
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                url = urlsplit(response.geturl())
                host = url.hostname or ""
                if (
                    url.scheme != "https"
                    or url.port not in (None, 443)
                    or url.username is not None
                    or url.password is not None
                    or not (
                        host in {"huggingface.co", "hf.co"}
                        or host.endswith((".hf.co", ".huggingface.co"))
                    )
                ):
                    raise TranscriberError(
                        "Untrusted model download origin.", code="model_download_origin_invalid"
                    )
                with _atomic_file(destination, directory_fd) as output:
                    _verify_model(response, spec, output)
            entry["downloaded_at"] = datetime.now(UTC).isoformat()
            _write_manifest(root / MODEL_MANIFEST, directory_fd, entry)
    except OSError as exc:
        raise TranscriberError(
            "Failed to download CrispASR model.",
            code="model_download_failed",
            details={"model_id": spec.id},
        ) from exc
    return {
        **entry,
        "downloaded": True,
        "skipped": False,
        "manifest_path": str(resolved / MODEL_MANIFEST),
    }


def download_models(
    model_ids: list[str] | None = None,
    *,
    models_dir: str | Path = "models",
    overwrite: bool = False,
    timeout_seconds: int = 60,
) -> dict:
    selected_ids = model_ids or recommended_model_ids()
    results = [
        download_model(
            model_id,
            models_dir=models_dir,
            overwrite=overwrite,
            timeout_seconds=timeout_seconds,
        )
        for model_id in selected_ids
    ]
    paths = resolve_recommended_model_paths(models_dir)
    return {
        "models_dir": paths["models_dir"],
        "requested_model_ids": selected_ids,
        "results": results,
        "ready": paths["ready"],
        "recommended_paths": {
            "english_model": paths["english_model"],
            "chinese_model": paths["chinese_model"],
            "lid_model": paths["lid_model"],
        },
        "missing_recommended": paths["missing_recommended"],
    }
