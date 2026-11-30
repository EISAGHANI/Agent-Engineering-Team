import json
import os
from urllib.parse import urlparse

from google.cloud import storage

from app.worker_core import run_project_tests


def _bucket_and_blob(uri: str) -> tuple[str, str]:
    parsed = urlparse(uri)
    if parsed.scheme != "gs" or not parsed.netloc or not parsed.path.lstrip("/"):
        raise ValueError("Expected a gs://bucket/object URI.")
    return parsed.netloc, parsed.path.lstrip("/")


def main() -> int:
    input_uri = os.environ["WORK_ITEM_URI"]
    result_uri = os.environ["RESULT_URI"]
    client = storage.Client()
    input_bucket, input_blob = _bucket_and_blob(input_uri)
    result_bucket, result_blob = _bucket_and_blob(result_uri)
    payload = json.loads(client.bucket(input_bucket).blob(input_blob).download_as_bytes())
    result = run_project_tests(payload["files"], cloud_sandbox=True)
    client.bucket(result_bucket).blob(result_blob).upload_from_string(
        result.model_dump_json(), content_type="application/json"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
