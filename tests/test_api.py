from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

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


def test_run_upload_edits_existing_project_and_returns_diff(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))

    def fake_run(task, workspace, settings):
        source = workspace / "src" / "app.py"
        assert source.read_text(encoding="utf-8") == "VALUE = 1\n"
        source.write_text("VALUE = 2\n", encoding="utf-8")
        return {
            "plan": "Plan",
            "implementation": "Updated existing module",
            "qa": "Tests passed",
            "review": "Approved",
            "summary": "Done",
        }

    archive_buffer = BytesIO()
    with ZipFile(archive_buffer, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("src/app.py", "VALUE = 1\n")
        archive.writestr("README.md", "# Existing app\n")

    monkeypatch.setattr(main, "run_engineering_crew", fake_run)
    response = TestClient(main.app).post(
        "/api/run-upload",
        data={"task": "Change VALUE to two in the existing application."},
        files={"project_zip": ("source.zip", archive_buffer.getvalue(), "application/zip")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["files"]["src/app.py"] == "VALUE = 2\n"
    assert body["files"]["README.md"] == "# Existing app\n"
    assert "-VALUE = 1" in body["diff"]
    assert "+VALUE = 2" in body["diff"]
    assert list(tmp_path.iterdir()) == []


def test_run_upload_rejects_archives_containing_secrets(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    archive_buffer = BytesIO()
    with ZipFile(archive_buffer, "w") as archive:
        archive.writestr(".env", "API_KEY=not-for-agents")

    response = TestClient(main.app).post(
        "/api/run-upload",
        data={"task": "Change a setting in the uploaded source project."},
        files={"project_zip": ("source.zip", archive_buffer.getvalue(), "application/zip")},
    )

    assert response.status_code == 400
    assert "sensitive file path" in response.json()["detail"]
    assert list(tmp_path.iterdir()) == []


def test_run_repository_uses_public_archive_and_existing_workspace(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))

    archive_buffer = BytesIO()
    with ZipFile(archive_buffer, "w") as archive:
        archive.writestr("app.py", "VALUE = 1\n")

    def fake_download(repository_url):
        assert repository_url == "https://github.com/acme/demo"
        return archive_buffer.getvalue()

    def fake_run(task, workspace, settings):
        assert (workspace / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"
        return {
            "plan": "Plan",
            "implementation": "Implemented",
            "qa": "Tests passed",
            "review": "Approved",
            "summary": "Done",
        }

    monkeypatch.setattr(main, "fetch_public_repository_archive", fake_download)
    monkeypatch.setattr(main, "run_engineering_crew", fake_run)
    response = TestClient(main.app).post(
        "/api/run-repository",
        data={
            "task": "Change the current app while preserving its existing structure.",
            "repository_url": "https://github.com/acme/demo",
        },
    )

    assert response.status_code == 200
    assert response.json()["files"] == {"app.py": "VALUE = 1\n"}
    assert list(tmp_path.iterdir()) == []
