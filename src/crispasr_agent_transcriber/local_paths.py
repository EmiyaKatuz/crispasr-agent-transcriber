"""Validate filesystem locality before following Windows path indirections."""

from __future__ import annotations

import ctypes
import ntpath
import os
import re
from pathlib import Path

from .errors import PathValidationError

_WINDOWS = os.name == "nt"
# Windows ABI values are kept here so the path policy can also be tested on other hosts.
_REPARSE_POINT = 0x400
_LOCAL_LINK_TAGS = {0xA000000C, 0xA0000003}  # Symlink and mount point.


def _local_spelling(value: str) -> str:
    if "\x00" in value or "://" in value or value.lower().startswith(
        ("http:", "https:", "ftp:", "s3:", "gs:", "file:")
    ):
        raise PathValidationError("Only local filesystem paths are accepted.")
    windows = value.replace("/", "\\")
    if windows.startswith("\\\\?\\") and re.match(r"^[a-zA-Z]:\\", windows[4:]):
        return windows[4:] if _WINDOWS else value
    if windows.startswith(("\\\\", "\\??\\")):
        raise PathValidationError("Network and device paths are not accepted.")
    return value


def _drive_type(root: str) -> int:
    function = ctypes.WinDLL("kernel32", use_last_error=True).GetDriveTypeW
    function.argtypes = [ctypes.c_wchar_p]
    function.restype = ctypes.c_uint
    return function(root)


def _extended(path: str) -> str:
    return "\\\\?\\" + path


def _windows_local_path(value: str, *, strict: bool) -> Path:
    pending = ntpath.abspath(_local_spelling(value))
    for _ in range(40):
        pending = ntpath.abspath(_local_spelling(pending))
        drive, tail = ntpath.splitdrive(pending)
        if not re.fullmatch(r"[a-zA-Z]:", drive) or _drive_type(drive + "\\") not in {2, 3, 5, 6}:
            raise PathValidationError("Path must be on an identifiable local drive.")
        current = drive + "\\"
        parts = [part for part in tail.split("\\") if part]
        for index, part in enumerate(parts):
            current = ntpath.join(current, part)
            try:
                info = os.lstat(_extended(current))
            except FileNotFoundError:
                if strict:
                    raise
                return Path(_extended(pending) if len(pending) >= 248 else pending)
            if info.st_file_attributes & _REPARSE_POINT:
                if info.st_reparse_tag not in _LOCAL_LINK_TAGS:
                    raise PathValidationError("Cannot establish locality of this reparse point.")
                target = _local_spelling(os.readlink(_extended(current)))
                pending = ntpath.join(ntpath.dirname(current), target, *parts[index + 1:])
                break
        else:
            return Path(_extended(pending) if len(pending) >= 248 else pending)
    raise PathValidationError("Too many filesystem links while checking a local path.")


def resolve_local_path(value: str | Path, *, strict: bool = False) -> Path:
    raw = _local_spelling(str(value))
    expanded = _local_spelling(os.path.expanduser(raw))
    if _WINDOWS:
        return _windows_local_path(expanded, strict=strict)
    return Path(expanded).resolve(strict=strict)
