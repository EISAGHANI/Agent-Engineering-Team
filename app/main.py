import asyncio
import difflib
import logging
import tempfile
import uuid
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response

from app.archives import create_project_archive
from app.config import get_settings
from app.crew import run_engineering_crew
from app.files import validate_relative_path
from app.github_app import (
    StaleBaseBranchError,
    create_draft_pull_request,
    fetch_github_repository,
)
from app.project_archive import MAX_ARCHIVE_BYTES, extract_project_archive
from app.repository_sources import (
    fetch_public_repository_archive,
    parse_public_repository_url,
)
from app.schemas import ArchiveRequest, PublishPullRequest, RunRequest

app = FastAPI(
    title="Agent Engineering Team",
    description="A four-role CrewAI engineering workflow with an isolated test worker.",
    version="0.1.0",
)
logger = logging.getLogger(__name__)


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    return FileResponse(Path(__file__).parent.parent / "templates" / "index.html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/run")
async def run_task(request: RunRequest) -> dict:
    return await _run_task(request.task)


@app.post("/api/run-upload")
async def run_uploaded_project(
    task: Annotated[str, Form(min_length=10, max_length=12_000)],
    project_zip: Annotated[UploadFile, File()],
) -> dict:
    if not project_zip.filename or not project_zip.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Upload a .zip project archive.")
    archive_bytes = await project_zip.read(MAX_ARCHIVE_BYTES + 1)
    if len(archive_bytes) > MAX_ARCHIVE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"ZIP uploads may not exceed {MAX_ARCHIVE_BYTES} bytes.",
        )
    return await _run_task(task, archive_bytes)


@app.post("/api/run-repository")
async def run_repository_project(
    task: Annotated[str, Form(min_length=10, max_length=12_000)],
    repository_url: Annotated[str, Form(min_length=1, max_length=2_000)],
) -> dict:
    try:
        provider, _ = parse_public_repository_url(repository_url)
        if provider == "github":
            archive_bytes, source_repository = await asyncio.to_thread(
                fetch_github_repository, repository_url, get_settings()
            )
        else:
            archive_bytes = await asyncio.to_thread(
                fetch_public_repository_archive, repository_url
            )
            source_repository = None
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPError:
        logger.exception("Repository archive download failed")
        raise HTTPException(
            status_code=502, detail="Could not download the public repository."
        ) from None
    if source_repository:
        source_repository["can_publish_pr"] = get_settings().github_app_configured
    return await _run_task(task, archive_bytes, source_repository)


async def _run_task(
    task: str,
    archive_bytes: bytes | None = None,
    source_repository: dict[str, str | bool] | None = None,
) -> dict:
    settings = get_settings()
    run_id = uuid.uuid4().hex
    workspace_root = Path(settings.workspace_root)
    try:
        workspace_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=f"{run_id}-", dir=workspace_root) as temp_dir:
            workspace = Path(temp_dir)
            original_files = (
                extract_project_archive(archive_bytes, workspace)
                if archive_bytes is not None
                else {}
            )
            result = await asyncio.to_thread(
                run_engineering_crew, task, workspace, settings
            )
            files = {}
            for item in sorted(workspace.rglob("*")):
                if item.is_file():
                    relative = item.relative_to(workspace).as_posix()
                    validate_relative_path(relative)
                    files[relative] = item.read_text(encoding="utf-8")
            diff = _project_diff(original_files, files)
            return {
                "run_id": run_id,
                **result,
                "files": files,
                "diff": diff,
                "source_repository": source_repository,
            }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        logger.exception("Engineering workflow failed")
        raise HTTPException(
            status_code=502, detail="Engineering workflow failed."
        ) from None


@app.post("/api/publish-pr")
async def publish_draft_pull_request(request: PublishPullRequest) -> dict[str, str]:
    try:
        result = await asyncio.to_thread(
            create_draft_pull_request,
            get_settings(),
            request.repository_url,
            request.base_branch,
            request.base_sha,
            request.task,
            request.files,
            request.test_summary,
        )
        return result
    except StaleBaseBranchError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        logger.exception("Draft pull request creation failed")
        raise HTTPException(
            status_code=502, detail="Could not create the draft pull request."
        ) from None


def _project_diff(original_files: dict[str, str], final_files: dict[str, str]) -> str:
    diff_lines = []
    for path in sorted(original_files.keys() | final_files.keys()):
        before = original_files.get(path, "").splitlines(keepends=True)
        after = final_files.get(path, "").splitlines(keepends=True)
        if before == after:
            continue
        diff_lines.extend(
            difflib.unified_diff(
                before,
                after,
                fromfile=f"a/{path}" if path in original_files else "/dev/null",
                tofile=f"b/{path}" if path in final_files else "/dev/null",
            )
        )
    return "".join(diff_lines)


@app.post("/api/archive")
def download_archive(request: ArchiveRequest) -> Response:
    try:
        archive = create_project_archive(request.files)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=archive,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="engineering-project.zip"'},
    )
