import os
import signal
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from app.files import write_project_files
from app.schemas import TestResult

TEST_TIMEOUT_SECONDS = 45
OUTPUT_LIMIT_BYTES = 32_000
SANDBOX_CLI = "/usr/local/gcp/bin/sandbox"


def _sandbox_command(workspace: Path, sandbox_name: str) -> list[str]:
    # Pass only the workspace/runtime settings; Cloud Run sandboxes default to no egress.
    sandbox_test = (
        "import os, pytest; "
        "os.chdir(os.environ['PROJECT_WORKSPACE']); "
        "raise SystemExit(pytest.main(['-q', '--disable-warnings', '-p', 'no:cacheprovider']))"
    )
    return [
        SANDBOX_CLI,
        "do",
        "--sandbox-name",
        sandbox_name,
        "--stdin=false",
        "--workdir",
        str(workspace),
        "--env",
        f"PROJECT_WORKSPACE={workspace}",
        "--env",
        "PYTHONPATH=/app",
        "--env",
        "PYTHONDONTWRITEBYTECODE=1",
        "--env",
        "HOME=/tmp",
        "--",
        sys.executable,
        "-c",
        sandbox_test,
    ]


def _read_output(path: Path) -> str:
    data = path.read_bytes()[:OUTPUT_LIMIT_BYTES]
    text = data.decode("utf-8", errors="replace")
    if path.stat().st_size > OUTPUT_LIMIT_BYTES:
        text += "\n[output truncated]"
    return text


def run_project_tests(files: dict[str, str], cloud_sandbox: bool = False) -> TestResult:
    with tempfile.TemporaryDirectory(prefix="engineering-worker-") as temp_dir:
        root = Path(temp_dir)
        write_project_files(root, files)
        stdout_path = root / ".stdout"
        stderr_path = root / ".stderr"
        env = {
            "PATH": os.defpath,
            "HOME": temp_dir,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PIP_NO_INDEX": "1",
            "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
        }
        if os.name == "nt":
            for name in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP"):
                if name in os.environ:
                    env[name] = os.environ[name]
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            sandbox_name = f"agent-test-{uuid.uuid4().hex[:16]}"
            if cloud_sandbox:
                command = _sandbox_command(root, sandbox_name)
                process_env = os.environ.copy()
            else:
                command = [sys.executable, "-m", "pytest", "-q", "--disable-warnings"]
                process_env = env
            if not cloud_sandbox and sys.platform.startswith("linux"):
                # Apply the local worker's restrictions before pytest and its tests are exec'd.
                command = [
                    sys.executable,
                    "-m",
                    "app.no_network",
                    *command,
                ]
            process = subprocess.Popen(
                command,
                cwd=root,
                env=process_env,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                start_new_session=(os.name == "posix"),
            )
            try:
                exit_code = process.wait(timeout=TEST_TIMEOUT_SECONDS)
                timed_out = False
            except subprocess.TimeoutExpired:
                timed_out = True
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
                process.wait()
                if cloud_sandbox:
                    subprocess.run(
                        [SANDBOX_CLI, "delete", "--force", sandbox_name],
                        check=False,
                        capture_output=True,
                        timeout=10,
                    )
                exit_code = 124
        output = "\n".join(
            item for item in (_read_output(stdout_path), _read_output(stderr_path)) if item
        )
        return TestResult(
            passed=exit_code == 0,
            exit_code=exit_code,
            output=output or ("Tests passed." if exit_code == 0 else "Tests failed."),
            timed_out=timed_out,
        )
