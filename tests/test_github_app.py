import json
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest

from app.config import get_settings
from app.github_app import (
    StaleBaseBranchError,
    create_draft_pull_request,
    fetch_github_repository,
)


def _archive() -> bytes:
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("app.py", "VALUE = 1\n")
    return output.getvalue()


def _settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_APP_ID", "123")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", "not-used-by-token-mock")
    monkeypatch.setenv("GITHUB_APP_INSTALLATION_ID", "456")
    return get_settings()


def test_installation_token_is_scoped_to_repository_and_permissions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import github_app

    monkeypatch.setattr(github_app.jwt, "encode", lambda claims, key, algorithm: "app-jwt")
    seen = {}

    def fake_post(url, headers, json, **kwargs):
        seen.update(url=url, headers=headers, payload=json, kwargs=kwargs)
        return httpx.Response(
            201,
            json={"token": "short-lived-install-token"},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(github_app.httpx, "post", fake_post)
    token = github_app._installation_token(
        _settings(monkeypatch), "demo"
    )

    assert token == "short-lived-install-token"
    assert seen["url"].endswith("/app/installations/456/access_tokens")
    assert seen["headers"]["Authorization"] == "Bearer app-jwt"
    assert seen["payload"] == {
        "repositories": ["demo"],
        "permissions": {"contents": "write", "pull_requests": "write"},
    }


def test_private_github_import_scopes_token_and_does_not_forward_it_to_codeload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import github_app

    monkeypatch.setattr(
        github_app, "_installation_token", lambda settings, repo: "installation-token"
    )
    requests_seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        if request.url.path == "/repos/acme/demo":
            return httpx.Response(
                200,
                json={"private": True, "default_branch": "main"},
            )
        if request.url.path == "/repos/acme/demo/git/ref/heads/main":
            return httpx.Response(200, json={"object": {"sha": "a" * 40}})
        if request.url.host == "api.github.com":
            assert request.url.path.endswith(f"/zipball/{'a' * 40}")
            return httpx.Response(
                302,
                headers={
                    "location": f"https://codeload.github.com/acme/demo/zipball/{'a' * 40}"
                },
            )
        return httpx.Response(200, content=_archive())

    monkeypatch.setattr(
        github_app,
        "httpx",
        type(
            "HttpxProxy",
            (),
            {
                "Client": staticmethod(
                    lambda: httpx.Client(transport=httpx.MockTransport(handler))
                ),
                "post": httpx.post,
            },
        ),
    )

    archive, source = fetch_github_repository(
        "https://github.com/acme/demo", _settings(monkeypatch)
    )

    assert ZipFile(BytesIO(archive)).namelist() == ["app.py"]
    assert source == {
        "repository_url": "https://github.com/acme/demo",
        "owner": "acme",
        "repository": "demo",
        "base_branch": "main",
        "base_sha": "a" * 40,
    }
    assert requests_seen[-1].url.host == "codeload.github.com"
    assert "authorization" not in requests_seen[-1].headers
    assert requests_seen[0].headers["authorization"] == "Bearer installation-token"


def test_creates_new_branch_and_draft_pr(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import github_app

    monkeypatch.setattr(
        github_app, "_installation_token", lambda settings, repo: "installation-token"
    )
    requests_seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        if request.method == "GET" and "/git/ref/" in request.url.path:
            return httpx.Response(200, json={"object": {"sha": "a" * 40}})
        if request.method == "GET" and "/git/commits/" in request.url.path:
            return httpx.Response(200, json={"tree": {"sha": "b" * 40}})
        if request.method == "POST" and request.url.path.endswith("/git/trees"):
            payload = json.loads(request.content)
            assert payload["base_tree"] == "b" * 40
            assert payload["tree"] == [
                {"path": "app.py", "mode": "100644", "type": "blob", "content": "VALUE = 2\n"}
            ]
            return httpx.Response(201, json={"sha": "c" * 40})
        if request.method == "POST" and request.url.path.endswith("/git/commits"):
            payload = json.loads(request.content)
            assert payload["tree"] == "c" * 40
            assert payload["parents"] == ["a" * 40]
            return httpx.Response(201, json={"sha": "d" * 40})
        if request.method == "POST" and request.url.path.endswith("/git/refs"):
            payload = json.loads(request.content)
            assert payload["ref"].startswith("refs/heads/agent-engineering/")
            assert payload["sha"] == "d" * 40
            return httpx.Response(201, json={})
        if request.method == "POST" and request.url.path.endswith("/pulls"):
            payload = json.loads(request.content)
            assert payload["draft"] is True
            assert payload["base"] == "main"
            assert payload["head"].startswith("agent-engineering/")
            assert "Tests passed" in payload["body"]
            return httpx.Response(
                201,
                json={"number": 42, "html_url": "https://github.com/acme/demo/pull/42"},
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    monkeypatch.setattr(
        github_app,
        "httpx",
        type(
            "HttpxProxy",
            (),
            {
                "Client": staticmethod(
                    lambda: httpx.Client(transport=httpx.MockTransport(handler))
                ),
                "post": httpx.post,
            },
        ),
    )

    result = create_draft_pull_request(
        _settings(monkeypatch),
        "https://github.com/acme/demo",
        "main",
        "a" * 40,
        "Update the demo behavior.",
        {"app.py": "VALUE = 2\n"},
        "Tests passed",
    )

    assert result["number"] == "42"
    assert result["url"] == "https://github.com/acme/demo/pull/42"
    assert result["branch"].startswith("agent-engineering/")
    assert all(
        request.headers["authorization"] == "Bearer installation-token"
        for request in requests_seen
    )


def test_refuses_to_publish_if_base_branch_moved(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import github_app

    monkeypatch.setattr(
        github_app, "_installation_token", lambda settings, repo: "installation-token"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"object": {"sha": "b" * 40}})

    monkeypatch.setattr(
        github_app,
        "httpx",
        type(
            "HttpxProxy",
            (),
            {
                "Client": staticmethod(
                    lambda: httpx.Client(transport=httpx.MockTransport(handler))
                ),
                "post": httpx.post,
            },
        ),
    )

    with pytest.raises(StaleBaseBranchError):
        create_draft_pull_request(
            _settings(monkeypatch),
            "https://github.com/acme/demo",
            "main",
            "a" * 40,
            "Update the demo behavior.",
            {"app.py": "VALUE = 2\n"},
            "Tests passed",
        )
