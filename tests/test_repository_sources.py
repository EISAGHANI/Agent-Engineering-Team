from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest

from app.repository_sources import (
    fetch_public_repository_archive,
    parse_public_repository_url,
)


def _project_zip() -> bytes:
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("src/app.py", "print('hello')\n")
    return output.getvalue()


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/acme/demo", ("github", ("acme", "demo"))),
        ("https://github.com/acme/demo.git", ("github", ("acme", "demo"))),
        (
            "https://gitlab.com/group/subgroup/demo",
            ("gitlab", ("group", "subgroup", "demo")),
        ),
    ],
)
def test_parse_public_repository_urls(url: str, expected: tuple) -> None:
    assert parse_public_repository_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/acme/demo",
        "https://github.com@127.0.0.1/acme/demo",
        "https://github.com:444/acme/demo",
        "https://example.com/acme/demo",
        "https://github.com/acme/demo/tree/main",
    ],
)
def test_rejects_noncanonical_repository_urls(url: str) -> None:
    with pytest.raises(ValueError):
        parse_public_repository_url(url)


def test_fetches_github_default_branch_archive() -> None:
    requests_seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(str(request.url))
        if request.url.host == "api.github.com":
            return httpx.Response(200, json={"default_branch": "main"})
        return httpx.Response(200, content=_project_zip())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        archive = fetch_public_repository_archive(
            "https://github.com/acme/demo", client=client
        )

    assert ZipFile(BytesIO(archive)).namelist() == ["src/app.py"]
    assert requests_seen == [
        "https://api.github.com/repos/acme/demo",
        "https://codeload.github.com/acme/demo/zip/refs/heads/main",
    ]
    assert all(
        httpx.URL(url).host in ("api.github.com", "codeload.github.com")
        for url in requests_seen
    )


def test_fetches_gitlab_nested_project_archive() -> None:
    requests_seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(str(request.url))
        if "repository/archive.zip" not in request.url.path:
            return httpx.Response(
                200, json={"id": 123, "default_branch": "main"}
            )
        return httpx.Response(200, content=_project_zip())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        archive = fetch_public_repository_archive(
            "https://gitlab.com/group/subgroup/demo", client=client
        )

    assert ZipFile(BytesIO(archive)).namelist() == ["src/app.py"]
    assert requests_seen == [
        "https://gitlab.com/api/v4/projects/group%2Fsubgroup%2Fdemo",
        "https://gitlab.com/api/v4/projects/123/repository/archive.zip?sha=main",
    ]


def test_rejects_private_or_missing_repository() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(ValueError, match="only public repositories"),
    ):
        fetch_public_repository_archive(
            "https://github.com/acme/private", client=client
        )


def test_does_not_follow_archive_redirects() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            return httpx.Response(200, json={"default_branch": "main"})
        return httpx.Response(302, headers={"location": "https://127.0.0.1/private"})

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(ValueError, match="did not return an archive"),
    ):
        fetch_public_repository_archive(
            "https://github.com/acme/demo", client=client
        )


def test_rejects_oversized_repository_archive() -> None:
    from app.repository_sources import MAX_ARCHIVE_BYTES

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            return httpx.Response(200, json={"default_branch": "main"})
        return httpx.Response(
            200,
            headers={"content-length": str(MAX_ARCHIVE_BYTES + 1)},
            content=b"",
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(ValueError, match="may not exceed"),
    ):
        fetch_public_repository_archive(
            "https://github.com/acme/demo", client=client
        )
