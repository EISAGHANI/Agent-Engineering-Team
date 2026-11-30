from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from app.files import validate_files


def create_project_archive(files: dict[str, str]) -> bytes:
    safe_files = validate_files(files)
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        for path, content in safe_files:
            archive.writestr(path.as_posix(), content)
    return buffer.getvalue()
