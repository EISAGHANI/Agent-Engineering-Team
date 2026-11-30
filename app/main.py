import asyncio
import logging
import tempfile
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response

from app.archives import create_project_archive
from app.config import get_settings
from app.crew import run_engineering_crew
from app.files import validate_relative_path
from app.schemas import ArchiveRequest, RunRequest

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
    settings = get_settings()
    run_id = uuid.uuid4().hex
    workspace_root = Path(settings.workspace_root)
    try:
        workspace_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=f"{run_id}-", dir=workspace_root) as temp_dir:
            workspace = Path(temp_dir)
            result = await asyncio.to_thread(
                run_engineering_crew, request.task, workspace, settings
            )
            files = {}
            for item in sorted(workspace.rglob("*")):
                if item.is_file():
                    relative = item.relative_to(workspace).as_posix()
                    validate_relative_path(relative)
                    files[relative] = item.read_text(encoding="utf-8")
            return {"run_id": run_id, **result, "files": files}
    except Exception:
        logger.exception("Engineering workflow failed")
        raise HTTPException(
            status_code=502, detail="Engineering workflow failed."
        ) from None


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
