import hmac
import os
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, status

from app.schemas import TestRequest, TestResult
from app.worker_core import run_project_tests

app = FastAPI(title="Engineering Team Isolated Test Worker")


def require_worker_token(authorization: Annotated[str | None, Header()] = None) -> None:
    expected = os.getenv("WORKER_TOKEN", "")
    supplied = authorization.removeprefix("Bearer ").strip() if authorization else ""
    if not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/run", response_model=TestResult, dependencies=[Depends(require_worker_token)])
def run_tests(request: TestRequest) -> TestResult:
    try:
        return run_project_tests(request.files)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
