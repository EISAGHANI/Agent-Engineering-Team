import json
import time
import uuid

import httpx
import requests
from google.auth import default
from google.auth.transport.requests import Request
from google.cloud import storage

from app.config import Settings
from app.schemas import TestResult


def run_worker(files: dict[str, str], settings: Settings) -> TestResult:
    if settings.worker_mode == "http":
        if not settings.worker_token:
            raise RuntimeError("WORKER_TOKEN must be set before using the HTTP worker.")
        response = httpx.post(
            f"{settings.worker_url}/run",
            json={"files": files},
            headers={"Authorization": f"Bearer {settings.worker_token}"},
            timeout=settings.worker_timeout_seconds,
        )
        response.raise_for_status()
        return TestResult.model_validate(response.json())
    if settings.worker_mode == "cloud_run_job":
        return _run_cloud_job(files, settings)
    raise RuntimeError(f"Unsupported WORKER_MODE: {settings.worker_mode}")


def _run_cloud_job(files: dict[str, str], settings: Settings) -> TestResult:
    if not settings.worker_job_name or not settings.gcs_bucket or not settings.google_cloud_project:
        raise RuntimeError(
            "Cloud Run job mode requires WORKER_JOB_NAME, GCS_BUCKET, "
            "and GOOGLE_CLOUD_PROJECT."
        )
    run_id = uuid.uuid4().hex
    # Unique object names keep concurrent job executions' inputs and results separate.
    input_name = f"work-items/{run_id}/input.json"
    result_name = f"work-items/{run_id}/result.json"
    storage_client = storage.Client(project=settings.google_cloud_project)
    bucket = storage_client.bucket(settings.gcs_bucket)
    bucket.blob(input_name).upload_from_string(
        json.dumps({"files": files}), content_type="application/json"
    )

    job_name = settings.worker_job_name
    if job_name.startswith("projects/"):
        resource_name = job_name
    else:
        resource_name = (
            f"projects/{settings.google_cloud_project}/locations/"
            f"{settings.google_cloud_region}/jobs/{job_name}"
        )
    credentials, _ = default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    credentials.refresh(Request())
    response = requests.post(
        f"https://run.googleapis.com/v2/{resource_name}:run",
        headers={"Authorization": f"Bearer {credentials.token}"},
        json={
            "overrides": {
                "containerOverrides": [
                    {
                        "env": [
                            {"name": "WORK_ITEM_URI", "value": f"gs://{settings.gcs_bucket}/{input_name}"},
                            {"name": "RESULT_URI", "value": f"gs://{settings.gcs_bucket}/{result_name}"},
                        ]
                    }
                ]
            }
        },
        timeout=20,
    )
    response.raise_for_status()

    # jobs.run returns after starting an execution; the result object is the completion signal.
    result_blob = bucket.blob(result_name)
    deadline = time.monotonic() + settings.worker_timeout_seconds
    while time.monotonic() < deadline:
        if result_blob.exists():
            return TestResult.model_validate_json(result_blob.download_as_bytes())
        time.sleep(2)
    raise TimeoutError(
        "Cloud Run worker did not publish a result before WORKER_TIMEOUT_SECONDS."
    )
