import sys

import pytest
from fastapi.testclient import TestClient

from app import no_network, worker
from app.worker_core import _sandbox_command, _semgrep_report, run_project_tests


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


def test_semgrep_report_preserves_findings_and_scanner_errors() -> None:
    report = _semgrep_report(
        {
            "errors": [],
            "paths": {"scanned": ["app.py"]},
            "results": [
                {
                    "check_id": "agent-engineering.python.dynamic-code-execution",
                    "path": "app.py",
                    "start": {"line": 8},
                    "extra": {
                        "severity": "WARNING",
                        "message": "Avoid eval on untrusted input.",
                    },
                }
            ],
        },
        0,
        "",
    )

    assert report.status == "findings"
    assert report.findings[0].path == "app.py"
    assert report.findings[0].line == 8
    assert report.findings[0].severity == "WARNING"
    assert report.files_scanned == 1

    error = _semgrep_report({"errors": [{"message": "parse error"}]}, 0, "")
    assert error.status == "error"
    assert "parse error" in error.error
    clean = _semgrep_report({"errors": [], "results": []}, 0, "")
    assert clean.status == "passed"


def test_semgrep_mode_keeps_network_filter_without_test_memory_limit(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(no_network.sys, "platform", "linux")
    monkeypatch.setattr(no_network.sys, "argv", ["no_network", "--semgrep", "/usr/bin/semgrep"])
    monkeypatch.setattr(
        no_network, "_set_test_resource_limits", lambda: calls.append("test resource limits")
    )
    monkeypatch.setattr(
        no_network, "_set_scanner_output_limit", lambda: calls.append("scanner output limit")
    )
    monkeypatch.setattr(no_network, "install_network_filter", lambda: calls.append("network filter"))
    monkeypatch.setattr(no_network.os, "execv", lambda path, args: calls.append((path, args)))

    no_network.main()

    assert calls == [
        "scanner output limit",
        "network filter",
        ("/usr/bin/semgrep", ["/usr/bin/semgrep"]),
    ]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux seccomp is worker-only.")
def test_generated_tests_cannot_open_network_sockets() -> None:
    result = run_project_tests(
        {
            "test_network.py": (
                "import socket\n"
                "import pytest\n"
                "def test_network_is_blocked():\n"
                "    left, right = socket.socketpair()\n"
                "    left.close()\n"
                "    right.close()\n"
                "    with pytest.raises(PermissionError):\n"
                "        socket.socket()\n"
            )
        }
    )

    assert result.passed, result.output
