import re
from urllib.parse import quote, unquote, urlparse

import httpx

from app.project_archive import MAX_ARCHIVE_BYTES

GITHUB_API = "https://api.github.com"
GITHUB_ARCHIVE = "https://codeload.github.com"
GITLAB_API = "https://gitlab.com/api/v4"
SEGMENT_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")
BRANCH_PATTERN = re.compile(r"^[A-Za-z0-9._/-]+$")


def parse_public_repository_url(repository_url: str) -> tuple[str, tuple[str, ...]]:
    parsed = urlparse(repository_url.strip())
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Use a public HTTPS GitHub or GitLab repository URL.")

    host = (parsed.hostname or "").lower()
    segments = tuple(segment for segment in unquote(parsed.path).strip("/").split("/") if segment)
    if any(not SEGMENT_PATTERN.fullmatch(segment) or segment in (".", "..") for segment in segments):
        raise ValueError("Repository URL contains an invalid path.")
    if segments and segments[-1].lower().endswith(".git"):
        segments = (*segments[:-1], segments[-1][:-4])
    if host == "github.com" and len(segments) == 2:
        return "github", segments
    if host == "gitlab.com" and len(segments) >= 2:
        return "gitlab", segments
    raise ValueError(
        "Use a public repository URL such as https://github.com/owner/repo "
        "or https://gitlab.com/group/project."
    )


def _read_archive(response: httpx.Response) -> bytes:
    if response.status_code != 200:
        raise ValueError(f"Repository provider did not return an archive (HTTP {response.status_code}).")
    response.raise_for_status()
    content_length = response.headers.get("content-length")
    if content_length and int(content_length) > MAX_ARCHIVE_BYTES:
        raise ValueError(f"Repository archives may not exceed {MAX_ARCHIVE_BYTES} bytes.")
    archive = bytearray()
    for chunk in response.iter_bytes():
        archive.extend(chunk)
        if len(archive) > MAX_ARCHIVE_BYTES:
            raise ValueError(f"Repository archives may not exceed {MAX_ARCHIVE_BYTES} bytes.")
    return bytes(archive)


def _default_branch(payload: object) -> str:
    if not isinstance(payload, dict):
        raise TypeError("Repository provider returned invalid project metadata.")
    branch = payload.get("default_branch")
    if (
        not isinstance(branch, str)
        or not BRANCH_PATTERN.fullmatch(branch)
        or branch.startswith("/")
        or branch.endswith("/")
        or "//" in branch
        or any(part in ("", ".", "..") or part.endswith(".lock") for part in branch.split("/"))
        or ".." in branch
        or "@{" in branch
    ):
        raise ValueError("Could not determine a valid repository default branch.")
    return branch


def fetch_public_repository_archive(
    repository_url: str, client: httpx.Client | None = None
) -> bytes:
    provider, path = parse_public_repository_url(repository_url)
    own_client = client is None
    http = client or httpx.Client(timeout=20, follow_redirects=False)
    try:
        if provider == "github":
            owner, repository = path
            metadata = http.get(f"{GITHUB_API}/repos/{quote(owner)}/{quote(repository)}")
            if metadata.status_code == 404:
                raise ValueError("Repository not found or private; only public repositories are supported.")
            if metadata.status_code != 200:
                raise ValueError(f"GitHub API returned HTTP {metadata.status_code}.")
            default_branch = _default_branch(metadata.json())
            archive_url = (
                f"{GITHUB_ARCHIVE}/{quote(owner)}/{quote(repository)}"
                f"/zip/refs/heads/{quote(default_branch, safe='')}"
            )
            with http.stream("GET", archive_url) as response:
                return _read_archive(response)

        encoded_path = quote("/".join(path), safe="")
        metadata = http.get(f"{GITLAB_API}/projects/{encoded_path}")
        if metadata.status_code == 404:
            raise ValueError("Repository not found or private; only public repositories are supported.")
        if metadata.status_code != 200:
            raise ValueError(f"GitLab API returned HTTP {metadata.status_code}.")
        project = metadata.json()
        if not isinstance(project, dict):
            raise TypeError("GitLab returned invalid project metadata.")
        project_id = project.get("id")
        default_branch = _default_branch(project)
        if type(project_id) is not int or project_id < 1:
            raise ValueError("Could not determine the GitLab project identifier.")
        with http.stream(
            "GET",
            f"{GITLAB_API}/projects/{project_id}/repository/archive.zip",
            params={"sha": default_branch},
        ) as response:
            return _read_archive(response)
    finally:
        if own_client:
            http.close()
