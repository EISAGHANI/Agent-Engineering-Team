import stat
import zlib
from io import BytesIO
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

from app.files import (
    MAX_FILE_BYTES,
    MAX_FILE_COUNT,
    MAX_TOTAL_BYTES,
    validate_relative_path,
)

MAX_ARCHIVE_BYTES = 10_000_000
MAX_ARCHIVE_ENTRIES = 2_000
MAX_COMPRESSION_RATIO = 100
IGNORED_DIRECTORIES = {
    ".git",
    ".idea",
    ".pytest_cache",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
    "venv",
}
SECRET_NAMES = {
    "credentials.json",
    "id_ed25519",
    "id_rsa",
    "service-account.json",
    "token.json",
}
SECRET_SUFFIXES = {".key", ".pem", ".p12", ".pfx", ".jks", ".keystore"}


def _safe_archive_path(raw_path: str) -> tuple[Path, bool]:
    is_directory = raw_path.endswith("/")
    path_text = raw_path[:-1] if is_directory else raw_path
    normalized = PurePosixPath(path_text.replace("\\", "/"))
    if (
        not path_text
        or "\x00" in path_text
        or normalized.is_absolute()
        or ":" in path_text
        or any(part in ("", ".", "..") for part in normalized.parts)
    ):
        raise ValueError("File path must be a safe, relative project path.")
    if any(part.lower() in IGNORED_DIRECTORIES for part in normalized.parts):
        return Path(), is_directory
    lower_name = normalized.name.lower()
    if (
        lower_name.startswith(".env")
        or lower_name in SECRET_NAMES
        or Path(lower_name).suffix in SECRET_SUFFIXES
        or any(part.lower() in {".ssh", ".aws"} for part in normalized.parts)
    ):
        raise ValueError(f"Archive contains a sensitive file path: {raw_path}")
    relative = validate_relative_path(path_text)
    return Path(*relative.parts), is_directory


def extract_project_archive(archive_bytes: bytes, destination: Path) -> dict[str, str]:
    if not archive_bytes or len(archive_bytes) > MAX_ARCHIVE_BYTES:
        raise ValueError(f"ZIP uploads must be between 1 byte and {MAX_ARCHIVE_BYTES} bytes.")

    extracted: dict[str, str] = {}
    seen_paths: set[str] = set()
    total_bytes = 0
    try:
        with ZipFile(BytesIO(archive_bytes)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ARCHIVE_ENTRIES:
                raise ValueError(f"ZIP archives may contain at most {MAX_ARCHIVE_ENTRIES} entries.")
            for entry in entries:
                relative, is_directory = _safe_archive_path(entry.filename)
                if not relative.parts:
                    continue
                if entry.flag_bits & 0x1:
                    raise ValueError("Encrypted ZIP entries are not supported.")
                mode = entry.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise ValueError("ZIP archives containing symbolic links are not supported.")
                if is_directory:
                    continue
                key = relative.as_posix().casefold()
                if key in seen_paths:
                    raise ValueError(f"ZIP archive contains duplicate paths: {entry.filename}")
                seen_paths.add(key)
                if entry.file_size > MAX_FILE_BYTES:
                    raise ValueError(f"{entry.filename} exceeds the per-file size limit.")
                if entry.file_size and entry.compress_size == 0:
                    raise ValueError(f"ZIP entry has an invalid compression size: {entry.filename}")
                if entry.compress_size and entry.file_size / entry.compress_size > MAX_COMPRESSION_RATIO:
                    raise ValueError(f"{entry.filename} has an unsafe compression ratio.")
                total_bytes += entry.file_size
                if total_bytes > MAX_TOTAL_BYTES:
                    raise ValueError("Unpacked project files exceed the total size limit.")
                if len(extracted) >= MAX_FILE_COUNT:
                    raise ValueError(f"Projects may contain at most {MAX_FILE_COUNT} files.")
                try:
                    content = archive.read(entry).decode("utf-8")
                except (BadZipFile, UnicodeDecodeError, RuntimeError, zlib.error) as exc:
                    raise ValueError(f"{entry.filename} must be an unencrypted UTF-8 text file.") from exc
                if "\x00" in content:
                    raise ValueError(f"{entry.filename} is not a supported text source file.")
                target = destination.joinpath(*relative.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
                extracted[relative.as_posix()] = content
    except (BadZipFile, OSError) as exc:
        raise ValueError("Uploaded file is not a valid ZIP archive.") from exc
    if not extracted:
        raise ValueError("ZIP archive does not contain supported project source files.")
    return extracted
