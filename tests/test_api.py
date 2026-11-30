from io import BytesIO
from zipfile import ZipFile

from fastapi.testclient import TestClient

from app import main


def test_home_page_is_served() -> None:
    response = TestClient(main.app).get("/")

    assert response.status_code == 200
    assert "four-agent engineering team" in response.text


def test_run_returns_agent_reports_and_generated_files(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))

    def fake_run(task, workspace, settings):
        (workspace / "app.py").write_text("print('hello')", encoding="utf-8")
        return {
            "plan": "Plan",
            "implementation": "Implemented",
            "qa": "Tests passed",
            "review": "Approved",
            "summary": "Done",
        }

    monkeypatch.setattr(main, "run_engineering_crew", fake_run)
    response = TestClient(main.app).post(
        "/api/run", json={"task": "Create a small demo app."}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["review"] == "Approved"
    assert body["files"] == {"app.py": "print('hello')"}
    assert list(tmp_path.iterdir()) == []


def test_run_hides_internal_error_details_and_logs_exception(
    monkeypatch, tmp_path, caplog
) -> None:
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))

    def fail_run(task, workspace, settings):
        raise RuntimeError("provider response contained sensitive details")

    monkeypatch.setattr(main, "run_engineering_crew", fail_run)
    response = TestClient(main.app).post(
        "/api/run", json={"task": "Create a small demo app."}
    )

    assert response.status_code == 502
    assert response.json() == {"detail": "Engineering workflow failed."}
    assert "sensitive details" not in response.text
    assert "sensitive details" in caplog.text
    assert list(tmp_path.iterdir()) == []


def test_archive_endpoint_returns_valid_project_zip() -> None:
    response = TestClient(main.app).post(
        "/api/archive",
        json={"files": {"src/app.py": "print('hello')", "README.md": "# Demo"}},
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert 'attachment; filename="engineering-project.zip"' == response.headers[
        "content-disposition"
    ]
    with ZipFile(BytesIO(response.content)) as archive:
        assert archive.namelist() == ["src/app.py", "README.md"]
        assert archive.read("src/app.py").decode() == "print('hello')"


def test_archive_endpoint_rejects_traversal_paths() -> None:
    response = TestClient(main.app).post(
        "/api/archive", json={"files": {"../outside.txt": "not safe"}}
    )

    assert response.status_code == 400
