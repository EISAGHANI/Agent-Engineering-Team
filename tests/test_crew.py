from pathlib import Path
from types import SimpleNamespace

from app import crew
from app.config import get_settings


def test_four_agent_crew_is_built_with_scoped_tools(monkeypatch, tmp_path: Path) -> None:
    class FakeAgent:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class FakeTask:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.output = None

    class FakeCrew:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def kickoff(self, inputs):
            assert inputs == {"user_request": "Create a sample project."}
            agents = self.kwargs["agents"]
            assert [agent.kwargs["role"] for agent in agents] == [
                "Planner and Requirements Engineer",
                "Software Engineer",
                "QA and Test Engineer",
                "Code Reviewer",
            ]
            assert {tool.name for tool in agents[1].kwargs["tools"]} == {
                "list_project_files",
                "read_project_file",
                "write_project_file",
            }
            assert {tool.name for tool in agents[2].kwargs["tools"]} == {
                "run_project_tests"
            }
            assert {tool.name for tool in agents[3].kwargs["tools"]} == {
                "read_project_files"
            }
            for index, task in enumerate(self.kwargs["tasks"]):
                task.output = SimpleNamespace(raw=f"output-{index}")
            return SimpleNamespace(raw="reviewed")

    monkeypatch.setattr(crew, "LLM", lambda **kwargs: kwargs)
    monkeypatch.setattr(crew, "Agent", FakeAgent)
    monkeypatch.setattr(crew, "Task", FakeTask)
    monkeypatch.setattr(crew, "Crew", FakeCrew)

    result = crew.run_engineering_crew(
        "Create a sample project.", tmp_path, get_settings()
    )

    assert result == {
        "plan": "output-0",
        "implementation": "output-1",
        "qa": "output-2",
        "review": "output-3",
        "summary": "reviewed",
        "security_scan": {"status": "not_run", "findings": [], "error": ""},
    }
