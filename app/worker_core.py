import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from app.files import write_project_files
from app.schemas import SecurityFinding, SecurityScanResult, TestResult

TEST_TIMEOUT_SECONDS = 45
SEMGREP_TIMEOUT_SECONDS = 30
OUTPUT_LIMIT_BYTES = 32_000
SANDBOX_CLI = "/usr/local/gcp/bin/sandbox"
SEMGREP_RULES = Path(__file__).resolve().parent.parent / "semgrep-rules.yml"


def _sandbox_command(
    workspace: Path, sandbox_name: str, command: list[str] | None = None
) -> list[str]:
    # Pass only the workspace/runtime settings; Cloud Run sandboxes default to no egress.
    if command is None:
        sandbox_test = (
            "import os, pytest; "
            "os.chdir(os.environ['PROJECT_WORKSPACE']); "
            "raise SystemExit(pytest.main(['-q', '--disable-warnings', '-p', 'no:cacheprovider']))"
        )
        command = [sys.executable, "-c", sandbox_test]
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
        *command,
    ]


def _read_output(path: Path) -> str:
    data = path.read_bytes()[:OUTPUT_LIMIT_BYTES]
    text = data.decode("utf-8", errors="replace")
    if path.stat().st_size > OUTPUT_LIMIT_BYTES:
        text += "\n[output truncated]"
    return text


def _semgrep_report(payload: object, exit_code: int, stderr: str) -> SecurityScanResult:
    if not isinstance(payload, dict):
        return SecurityScanResult(status="error", error="Semgrep returned invalid JSON.")
    errors = payload.get("errors", [])
    if exit_code != 0 or errors:
        error_messages = [
            item["message"]
            for item in errors
            if isinstance(item, dict) and isinstance(item.get("message"), str)
        ] if isinstance(errors, list) else []
        detail = stderr.strip() or "\n".join(error_messages) or "Semgrep reported a scan error."
        return SecurityScanResult(status="error", error=detail[:2_000])

    raw_findings = payload.get("results", [])
    if not isinstance(raw_findings, list):
        return SecurityScanResult(status="error", error="Semgrep returned invalid findings.")
    paths = payload.get("paths", {})
    scanned_paths = paths.get("scanned", []) if isinstance(paths, dict) else []
    if not isinstance(scanned_paths, list):
        return SecurityScanResult(status="error", error="Semgrep returned invalid scan paths.")
    findings = []
    for item in raw_findings[:100]:
        if not isinstance(item, dict):
            continue
        extra = item.get("extra")
        start = item.get("start")
        if not isinstance(extra, dict) or not isinstance(start, dict):
            continue
        path = item.get("path")
        rule_id = item.get("check_id")
        line = start.get("line")
        if not isinstance(path, str) or not isinstance(rule_id, str) or not isinstance(line, int):
            continue
        findings.append(
            SecurityFinding(
                rule_id=rule_id[:256],
                severity=str(extra.get("severity", "INFO"))[:32],
                message=str(extra.get("message", "Potential security issue."))[:2_000],
                path=Path(path).as_posix()[:1_000],
                line=line,
            )
        )
    return SecurityScanResult(
        status="findings" if findings else "passed",
        findings=findings,
        files_scanned=len(scanned_paths),
        truncated=len(raw_findings) > 100,
    )


def _run_semgrep(workspace: Path, cloud_sandbox: bool = False) -> SecurityScanResult:
    scanner = shutil.which("semgrep")
    if not scanner:
        return SecurityScanResult(status="error", error="Semgrep is not installed in the worker.")
    try:
        rules = SEMGREP_RULES.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return SecurityScanResult(status="error", error=f"Could not load local Semgrep rules: {exc}")

    rules_path = workspace / f".agent-semgrep-{uuid.uuid4().hex}.yml"
    try:
        rules_path.write_text(rules, encoding="utf-8")
    except OSError as exc:
        return SecurityScanResult(
            status="error",
            error=f"Could not prepare local Semgrep rules: {str(exc)[:1_000]}",
        )
    try:
        with tempfile.TemporaryDirectory(prefix="engineering-semgrep-") as temp_dir:
            root = Path(temp_dir)
            stdout_path = root / "stdout"
            stderr_path = root / "stderr"
            env = {
                "PATH": os.pathsep.join((str(Path(scanner).parent), os.defpath)),
                "HOME": temp_dir,
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
                "XDG_CACHE_HOME": temp_dir,
            }
            if os.name == "nt":
                for name in (
                    "SYSTEMROOT",
                    "WINDIR",
                    "TEMP",
                    "TMP",
                    "LOCALAPPDATA",
                    "APPDATA",
                    "USERPROFILE",
                    "HOMEDRIVE",
                    "HOMEPATH",
                ):
                    if name in os.environ:
                        env[name] = os.environ[name]
            command = [
                scanner,
                "scan",
                "--config",
                str(rules_path),
                "--json",
                "--metrics=off",
                "--disable-version-check",
                "--quiet",
                "--no-git-ignore",
                "--jobs",
                "1",
                ".",
            ]
            with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
                sandbox_name = f"agent-scan-{uuid.uuid4().hex[:16]}"
                if cloud_sandbox:
                    process_command = _sandbox_command(workspace, sandbox_name, command)
                    process_env = os.environ.copy()
                else:
                    process_command = command
                    process_env = env
                    if sys.platform.startswith("linux"):
                        process_command = [
                            sys.executable,
                            "-m",
                            "app.no_network",
                            "--semgrep",
                            *command,
                        ]
                process = subprocess.Popen(
                    process_command,
                    cwd=workspace,
                    env=process_env,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout,
                    stderr=stderr,
                    start_new_session=(os.name == "posix"),
                )
                try:
                    exit_code = process.wait(timeout=SEMGREP_TIMEOUT_SECONDS)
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
            stdout_text = _read_output(stdout_path)
            stderr_text = _read_output(stderr_path)
    except (OSError, subprocess.SubprocessError) as exc:
        return SecurityScanResult(
            status="error",
            error=f"Could not run Semgrep: {str(exc)[:1_000]}",
        )
    finally:
        rules_path.unlink(missing_ok=True)
    if timed_out:
        return SecurityScanResult(status="error", error="Semgrep scan exceeded its time limit.")
    try:
        payload = json.loads(stdout_text)
    except ValueError:
        detail = stderr_text.strip() or "Semgrep did not return valid JSON."
        return SecurityScanResult(status="error", error=detail[:2_000])
    return _semgrep_report(payload, exit_code, stderr_text)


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
        security_scan = _run_semgrep(root, cloud_sandbox=cloud_sandbox)
        return TestResult(
            passed=exit_code == 0,
            exit_code=exit_code,
            output=output or ("Tests passed." if exit_code == 0 else "Tests failed."),
            timed_out=timed_out,
            security_scan=security_scan,
        )
