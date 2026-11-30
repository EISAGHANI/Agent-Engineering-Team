from pydantic import BaseModel, Field


class RunRequest(BaseModel):
    task: str = Field(min_length=10, max_length=12_000)


class TestRequest(BaseModel):
    files: dict[str, str] = Field(min_length=1, max_length=100)


class ArchiveRequest(BaseModel):
    files: dict[str, str] = Field(min_length=1, max_length=100)


class TestResult(BaseModel):
    passed: bool
    exit_code: int
    output: str
    timed_out: bool = False
