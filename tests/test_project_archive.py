from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from app.project_archive import extract_project_archive


def _archive(entries: list[tuple[str, str]]) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        for path, content in entries:
            archive.writestr(path, content)
    return buffer.getvalue()


def test_extracts_source_and_skips_repository_generated_files(tmp_path: Path) -> None:
    contents = _archive(
        [
            ("src/app.py", "print('hello')\n"),
            (".git/config", "private repository internals"),
            ("node_modules/package/index.js", "generated dependency"),
        ]
    )

    extracted = extract_project_archive(contents, tmp_path)

    assert extracted == {"src/app.py": "print('hello')\n"}
    assert sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*") if path.is_file()) == [
        "src/app.py"
    ]


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("../outside.py", "safe, relative"),
        (r"..\outside.py", "safe, relative"),
        (".env", "sensitive file path"),
        ("config/id_rsa", "sensitive file path"),
    ],
)
def test_rejects_unsafe_or_secret_paths(tmp_path: Path, path: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        extract_project_archive(_archive([(path, "not safe")]), tmp_path)


def test_rejects_symbolic_links(tmp_path: Path) -> None:
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        info = ZipInfo("src/link.py")
        info.create_system = 3
        info.external_attr = (0o120777 << 16) | 0xA000
        archive.writestr(info, "target.py")

    with pytest.raises(ValueError, match="symbolic links"):
        extract_project_archive(buffer.getvalue(), tmp_path)


def test_rejects_compression_bomb_ratio(tmp_path: Path) -> None:
    content = "A" * 100_000

    with pytest.raises(ValueError, match="compression ratio"):
        extract_project_archive(_archive([("src/data.txt", content)]), tmp_path)
