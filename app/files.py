from pathlib import Path, PurePosixPath

MAX_FILE_BYTES = 256_000
MAX_TOTAL_BYTES = 2_000_000
MAX_FILE_COUNT = 100
BLOCKED_PARTS = {".git", ".ssh", "__pycache__"}
BLOCKED_NAMES = {".env", "id_rsa", "id_ed25519", "credentials.json"}


def validate_relative_path(raw_path: str) -> PurePosixPath:
    path = PurePosixPath(raw_path.replace("\\", "/"))
    if (
        not raw_path
        or "\x00" in raw_path
        or path.is_absolute()
        or any(part in ("", ".", "..") for part in path.parts)
        or any(part.lower() in BLOCKED_PARTS for part in path.parts)
        or path.name.lower() in BLOCKED_NAMES
        or ":" in raw_path
    ):
        raise ValueError("File path must be a safe, relative project path.")
    return path


def validate_files(files: dict[str, str]) -> list[tuple[PurePosixPath, str]]:
    if not files or len(files) > MAX_FILE_COUNT:
        raise ValueError(f"Provide between 1 and {MAX_FILE_COUNT} project files.")
    safe_files = []
    total_bytes = 0
    for raw_path, content in files.items():
        path = validate_relative_path(raw_path)
        size = len(content.encode("utf-8"))
        if size > MAX_FILE_BYTES:
            raise ValueError(f"{raw_path} exceeds the per-file size limit.")
        total_bytes += size
        safe_files.append((path, content))
    if total_bytes > MAX_TOTAL_BYTES:
        raise ValueError("Project files exceed the total size limit.")
    return safe_files


def write_project_files(root: Path, files: dict[str, str]) -> None:
    for relative_path, content in validate_files(files):
        destination = root.joinpath(*relative_path.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")
