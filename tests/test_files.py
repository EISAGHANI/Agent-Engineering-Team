import pytest

from app.files import validate_files, validate_relative_path


@pytest.mark.parametrize(
    "path",
    ["../secret.txt", "folder/../../secret.txt", "/etc/passwd", r"C:\temp\file.py", ".env", ".git/config"],
)
def test_rejects_unsafe_file_paths(path: str) -> None:
    with pytest.raises(ValueError):
        validate_relative_path(path)


def test_accepts_nested_project_file() -> None:
    assert validate_relative_path("src/app.py").as_posix() == "src/app.py"


def test_rejects_oversized_project() -> None:
    with pytest.raises(ValueError, match="total size"):
        validate_files({f"file-{index}.txt": "x" * 250_000 for index in range(9)})
