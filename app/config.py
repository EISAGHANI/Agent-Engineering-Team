import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    llm_model: str
    llm_base_url: str
    llm_api_key: str | None
    worker_mode: str
    worker_url: str
    worker_token: str
    worker_timeout_seconds: int
    worker_job_name: str
    gcs_bucket: str
    google_cloud_project: str
    google_cloud_region: str
    workspace_root: str


def get_settings() -> Settings:
    return Settings(
        llm_model=os.getenv("LLM_MODEL", "ollama/llama3.2"),
        llm_base_url=os.getenv("LLM_BASE_URL", "http://localhost:11434"),
        llm_api_key=os.getenv("LLM_API_KEY") or None,
        worker_mode=os.getenv("WORKER_MODE", "http"),
        worker_url=os.getenv("WORKER_URL", "http://worker:8081").rstrip("/"),
        worker_token=os.getenv("WORKER_TOKEN", ""),
        worker_timeout_seconds=int(os.getenv("WORKER_TIMEOUT_SECONDS", "70")),
        worker_job_name=os.getenv("WORKER_JOB_NAME", ""),
        gcs_bucket=os.getenv("GCS_BUCKET", ""),
        google_cloud_project=os.getenv("GOOGLE_CLOUD_PROJECT", ""),
        google_cloud_region=os.getenv("GOOGLE_CLOUD_REGION", "us-central1"),
        workspace_root=os.getenv("WORKSPACE_ROOT", "/app/workspaces"),
    )
