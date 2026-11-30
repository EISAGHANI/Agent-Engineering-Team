import sys

import pytest
from fastapi.testclient import TestClient

from app import worker
from app.worker_core import _sandbox_command, run_project_tests


def test_worker_requires_bearer_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WORKER_TOKEN", "test-token")
    client = TestClient(worker.app)

    response = client.post("/run", json={"files": {"test_sample.py": "def test_ok(): pass"}})

    assert response.status_code == 401


def test_worker_runs_fixed_pytest_suite() -> None:
    result = run_project_tests(
        {"test_sample.py": "def test_addition():\n    assert 2 + 2 == 4\n"}
    )

    assert result.passed
    assert "1 passed" in result.output


def test_cloud_sandbox_command_keeps_egress_blocked(tmp_path) -> None:
    command = _sandbox_command(tmp_path, "agent-test-example")

    assert command[:4] == [
        "/usr/local/gcp/bin/sandbox",
        "do",
        "--sandbox-name",
        "agent-test-example",
    ]
    assert "--allow-egress" not in command
    assert "--stdin=false" in command
    assert command.count("--env") == 4
    assert command[-2] == "-c"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux seccomp is worker-only.")
def test_generated_tests_cannot_open_network_sockets() -> None:
    result = run_project_tests(
        {
            "test_network.py": (
                "import socket\n"
                "import pytest\n"
                "def test_network_is_blocked():\n"
                "    with pytest.raises(PermissionError):\n"
                "        socket.socket()\n"
            )
        }
    )

    assert result.passed, result.output
