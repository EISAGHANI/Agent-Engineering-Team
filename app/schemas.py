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


class TestResult(BaseModel):
    passed: bool
    exit_code: int
    output: str
    timed_out: bool = False
