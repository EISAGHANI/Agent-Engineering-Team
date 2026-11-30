from typing import Literal

from pydantic import BaseModel, Field


class RunRequest(BaseModel):
    task: str = Field(min_length=10, max_length=12_000)


class TestRequest(BaseModel):
    files: dict[str, str] = Field(min_length=1, max_length=100)


class ArchiveRequest(BaseModel):
    files: dict[str, str] = Field(min_length=1, max_length=100)


class PublishPullRequest(BaseModel):
    repository_url: str = Field(min_length=1, max_length=2_000)
    base_branch: str = Field(min_length=1, max_length=255)
    base_sha: str = Field(min_length=40, max_length=64)
    task: str = Field(min_length=10, max_length=12_000)
    files: dict[str, str] = Field(min_length=1, max_length=100)
    test_summary: str = Field(default="", max_length=5_000)


class SecurityFinding(BaseModel):
    rule_id: str
    severity: str
    message: str
    path: str
    line: int


class SecurityScanResult(BaseModel):
    status: Literal["passed", "findings", "error", "not_run"] = "not_run"
    findings: list[SecurityFinding] = Field(default_factory=list)
    files_scanned: int = 0
    error: str = ""
    truncated: bool = False


class TestResult(BaseModel):
    passed: bool
    exit_code: int
    output: str
    timed_out: bool = False
    security_scan: SecurityScanResult = Field(default_factory=SecurityScanResult)
