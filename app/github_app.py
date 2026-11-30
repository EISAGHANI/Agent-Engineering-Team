import re
import time
import uuid
from urllib.parse import quote, urlparse

import httpx
import jwt

from app.config import Settings
from app.files import validate_files
from app.repository_sources import (
    GITHUB_API,
    _default_branch,
    _read_archive,
    parse_public_repository_url,
)

API_VERSION = "2026-03-10"
SHA_PATTERN = re.compile(r"^[0-9a-f]{40,64}$")


class StaleBaseBranchError(ValueError):
    pass


def _app_jwt(settings: Settings) -> str:
    if not settings.github_app_configured:
        raise ValueError("GitHub App integration is not configured.")
    now = int(time.time())
    return jwt.encode(
        {"iat": now - 60, "exp": now + 540, "iss": settings.github_app_id},
        settings.github_app_private_key.replace("\\n", "\n"),
        algorithm="RS256",
    )


def _headers(token: str) -> dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": API_VERSION,
    }


def _installation_token(settings: Settings, repository: str) -> str:
    url = (
        f"{GITHUB_API}/app/installations/"
        f"{quote(settings.github_app_installation_id, safe='')}/access_tokens"
    )
    response = httpx.post(
        url,
        headers=_headers(_app_jwt(settings)),
        json={
            "repositories": [repository],
            "permissions": {"contents": "write", "pull_requests": "write"},
        },
        timeout=20,
        follow_redirects=False,
    )
    if response.status_code in (401, 403, 404):
        raise ValueError(
            "GitHub App cannot access this repository. Check the installation and its permissions."
        )
    response.raise_for_status()
    token = response.json().get("token")
    if not isinstance(token, str) or not token:
        raise RuntimeError("GitHub did not return an installation token.")
    return token


def _repo_parts(repository_url: str) -> tuple[str, str]:
    provider, parts = parse_public_repository_url(repository_url)
    if provider != "github" or len(parts) != 2:
        raise ValueError("Draft pull requests are supported for GitHub.com repositories only.")
    return parts[0], parts[1]


def _github_request(
    client: httpx.Client, method: str, path: str, token: str, **kwargs
) -> httpx.Response:
    response = client.request(
        method,
        f"{GITHUB_API}{path}",
        headers=_headers(token),
        timeout=30,
        follow_redirects=False,
        **kwargs,
    )
    if response.status_code in (401, 403, 404):
        raise ValueError(
            "GitHub App cannot access this repository or perform the requested operation."
        )
    response.raise_for_status()
    return response


def fetch_github_repository(
    repository_url: str, settings: Settings
) -> tuple[bytes, dict[str, str]]:
    owner, repository = _repo_parts(repository_url)
    token = (
        _installation_token(settings, repository)
        if settings.github_app_configured
        else None
    )
    with httpx.Client() as client:
        metadata_response = client.get(
            f"{GITHUB_API}/repos/{quote(owner)}/{quote(repository)}",
            headers=_headers(token) if token else {},
            timeout=20,
            follow_redirects=False,
        )
        if metadata_response.status_code == 404:
            raise ValueError(
                "Repository not found or private; install/configure the GitHub App to access it."
            )
        if metadata_response.status_code != 200:
            metadata_response.raise_for_status()
            raise ValueError(f"GitHub API returned HTTP {metadata_response.status_code}.")
        metadata = metadata_response.json()
        if not isinstance(metadata, dict):
            raise TypeError("GitHub returned invalid repository metadata.")
        if metadata.get("private") and not token:
            raise ValueError("Private repositories require a configured GitHub App installation.")
        branch = _default_branch(metadata)
        encoded_branch = quote(branch, safe="/")
        ref_response = client.get(
            f"{GITHUB_API}/repos/{quote(owner)}/{quote(repository)}"
            f"/git/ref/heads/{encoded_branch}",
            headers=_headers(token) if token else {},
            timeout=20,
            follow_redirects=False,
        )
        if ref_response.status_code != 200:
            ref_response.raise_for_status()
            raise ValueError("Could not read the GitHub repository's default branch.")
        base_sha = ref_response.json().get("object", {}).get("sha")
        if not isinstance(base_sha, str) or not SHA_PATTERN.fullmatch(base_sha):
            raise ValueError("GitHub returned an invalid default-branch commit.")

        archive_url = (
            f"{GITHUB_API}/repos/{quote(owner)}/{quote(repository)}"
            f"/zipball/{quote(base_sha, safe='')}"
        )
        headers = _headers(token) if token else {}
        with client.stream(
            "GET",
            archive_url,
            headers=headers,
            timeout=30,
            follow_redirects=False,
        ) as response:
            if response.status_code in (301, 302, 307, 308):
                location = response.headers.get("location", "")
                target = urlparse(location)
                if (
                    target.scheme != "https"
                    or target.hostname != "codeload.github.com"
                    or target.port not in (None, 443)
                    or target.username
                    or target.password
                ):
                    raise ValueError("GitHub returned an unexpected repository archive URL.")
                # GitHub's archive endpoint redirects to codeload; never forward App tokens there.
                with client.stream(
                    "GET", location, timeout=30, follow_redirects=False
                ) as archive_response:
                    archive = _read_archive(archive_response)
            else:
                archive = _read_archive(response)

    canonical_url = f"https://github.com/{owner}/{repository}"
    return archive, {
        "repository_url": canonical_url,
        "owner": owner,
        "repository": repository,
        "base_branch": branch,
        "base_sha": base_sha,
    }


def create_draft_pull_request(
    settings: Settings,
    repository_url: str,
    base_branch: str,
    base_sha: str,
    task: str,
    files: dict[str, str],
    test_summary: str,
) -> dict[str, str]:
    owner, repository = _repo_parts(repository_url)
    _default_branch({"default_branch": base_branch})
    if not SHA_PATTERN.fullmatch(base_sha):
        raise ValueError("Invalid base commit SHA.")
    safe_files = validate_files(files)
    token = _installation_token(settings, repository)
    repo_path = f"/repos/{quote(owner)}/{quote(repository)}"

    with httpx.Client() as client:
        ref = quote(f"heads/{base_branch}", safe="/")
        live_ref = _github_request(
            client, "GET", f"{repo_path}/git/ref/{ref}", token
        ).json()
        live_sha = live_ref.get("object", {}).get("sha")
        if live_sha != base_sha:
            raise StaleBaseBranchError(
                "The base branch changed during the agent run. Re-import the repository and retry."
            )
        base_commit = _github_request(
            client, "GET", f"{repo_path}/git/commits/{base_sha}", token
        ).json()
        base_tree = base_commit.get("tree", {}).get("sha")
        if not isinstance(base_tree, str):
            raise TypeError("Could not read the repository's base tree.")

        tree_response = _github_request(
            client,
            "POST",
            f"{repo_path}/git/trees",
            token,
            json={
                "base_tree": base_tree,
                "tree": [
                    {
                        "path": path.as_posix(),
                        "mode": "100644",
                        "type": "blob",
                        "content": content,
                    }
                    for path, content in safe_files
                ],
            },
        ).json()
        tree_sha = tree_response.get("sha")
        if not isinstance(tree_sha, str) or tree_sha == base_tree:
            raise ValueError("The engineering run did not produce any file changes.")
        commit = _github_request(
            client,
            "POST",
            f"{repo_path}/git/commits",
            token,
            json={
                "message": f"Agent engineering: {task.strip()[:120]}",
                "tree": tree_sha,
                "parents": [base_sha],
            },
        ).json()
        commit_sha = commit.get("sha")
        if not isinstance(commit_sha, str) or not SHA_PATTERN.fullmatch(commit_sha):
            raise RuntimeError("GitHub did not create the pull request commit.")

        head_branch = f"agent-engineering/{uuid.uuid4().hex[:12]}"
        _github_request(
            client,
            "POST",
            f"{repo_path}/git/refs",
            token,
            json={"ref": f"refs/heads/{head_branch}", "sha": commit_sha},
        )
        pr_body = (
            "## Agent engineering changes\n\n"
            f"**Task:** {task.strip()[:2_000]}\n\n"
            "### QA report\n\n"
            f"{test_summary.strip()[:5_000] or 'No test report provided.'}\n\n"
            "_Draft PR created by Agent Engineering Team. Review the diff and run CI before merging._"
        )
        pull = _github_request(
            client,
            "POST",
            f"{repo_path}/pulls",
            token,
            json={
                "title": f"Agent engineering: {task.strip()[:100]}",
                "head": head_branch,
                "base": base_branch,
                "body": pr_body,
                "draft": True,
            },
        ).json()
    html_url = pull.get("html_url")
    number = pull.get("number")
    if not isinstance(html_url, str) or type(number) is not int:
        raise TypeError("GitHub did not return the draft pull request details.")
    return {"url": html_url, "number": str(number), "branch": head_branch}
