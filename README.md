# Agent Engineering Team

A runnable MVP for a four-agent software workflow: Planner/Requirements, Software Engineer, QA/Test Engineer, and Reviewer. The control plane is a small FastAPI app that uses CrewAI and an OpenAI-compatible LLM endpoint. Generated project files are returned to the user; they are not written into this repository. QA runs a fixed `pytest` command in a separate worker container/job.

## What is included

- CrewAI agents run sequentially and share a scoped, temporary project workspace.
- The Engineer can write bounded text files only; traversal paths and common secret paths are rejected.
- Upload an existing `.zip` source project with a task to have the Engineer inspect and modify its files in place. The upload is limited to 10 MB compressed, 100 files, and 2 MB of UTF-8 text; `.git`, dependency/build/cache folders are skipped, and common secret files and symlinks are rejected. The workspace is temporary and the API returns the resulting project, a diff, and a ZIP download. Repository files are treated as untrusted input; do not include private source or secrets.
- Enter a public GitHub.com or GitLab.com repository URL to import its default branch. Configure a GitHub App to additionally import private GitHub repositories and create a draft PR containing the generated changes. The PR is always on a new branch and targets the original branch; the app never merges or writes directly to the base branch. See [GitHub App setup](docs/github-app.md).
- QA has one tool: run `pytest -q` in the isolated worker. It cannot ask the worker to execute arbitrary shell commands.
- The worker also runs a pinned Semgrep CLI against a small, version-controlled Python security ruleset. Findings are shown separately in the UI and draft PR context; they are advisory and do not block results or publishing. The scan uses local rules without registry access and reports scanner errors explicitly.
- In local Compose, Linux test and scanner processes run with network syscalls denied by seccomp (local socket pairs are allowed for subprocess coordination) and sanitized environments. Pytest has strict per-process resource limits; Semgrep has a fixed timeout and bounded output and relies on worker-container CPU, memory, and process limits. The GCP job uses Cloud Run sandboxes to execute generated tests with outbound networking blocked and without access to parent environment variables or metadata credentials.
- Docker Compose runs the API and worker as non-root, drops Linux capabilities, keeps the worker on an internal network, and does not mount the Docker socket or use privileged mode.
- GCP deployment samples use a scale-to-zero Cloud Run service and a separate one-task Cloud Run Job. The job receives only short-lived input/result object URIs and runs without an ingress server.

## Local development (Windows PowerShell)

Requirements: Docker Desktop with Compose, Python 3.12 for local tests, and [Ollama](https://ollama.com/) or another compatible LLM endpoint.

1. Start Ollama and download an open-weight model:

   ```powershell
   ollama pull llama3.2
   ```

2. Create local environment configuration and replace the worker token with a random value:

   ```powershell
   Copy-Item .env.example .env
   $token = [guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")
   (Get-Content .env) -replace '^WORKER_TOKEN=.*$', "WORKER_TOKEN=$token" | Set-Content .env
   ```

   The provided Compose configuration uses `host.docker.internal` to reach Ollama from Docker Desktop. For another endpoint, set `LLM_MODEL`, `LLM_BASE_URL`, and `LLM_API_KEY` in `.env`. Use a secret manager rather than a checked-in file outside local development.

3. Build and start the app:

   ```powershell
   docker compose up --build
   ```

   Open [http://localhost:8080](http://localhost:8080). The API documentation is at [http://localhost:8080/docs](http://localhost:8080/docs). Stop with `Ctrl+C`; remove containers with `docker compose down`.

The UI accepts a focused software request, then displays each role's report and generated files. Use **Download project ZIP** to export a safe, bounded archive of the generated project. For a GitHub repository import with the App configured, choose **Create draft PR** to publish reviewed changes on an isolated branch. The worker currently tests Python projects with pytest; it does not install generated dependencies or run user-selected commands.

## Run checks locally

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
ruff check app tests
pytest -q
```

The Linux-only network-isolation test is skipped on Windows. The shipped worker image is Linux-based and installs `libseccomp2`; CI runs that test on Ubuntu. The Cloud Run sandbox launcher is a Preview feature and must be enabled for the GCP worker job.

## Deploy to Google Cloud

See [deploy/gcp/README.md](deploy/gcp/README.md) for image builds, least-privilege service accounts, the Cloud Run service/job setup, IAM-authenticated access, and cost guardrails. The YAML templates are in `deploy/gcp/`.

The default model endpoint is local Ollama. A Cloud Run service cannot reach your laptop's `host.docker.internal`; set a reachable OpenAI-compatible endpoint and store any API key in Secret Manager. Inference is not included in Cloud Run's free allowances.

## Security and cost

Read [SECURITY.md](SECURITY.md) before exposing or deploying the app. Local Compose binds only to loopback. The Cloud Run service template does not grant public invocation. Free-tier eligibility and actual cost depend on billing-account-wide usage, region, quotas, storage/networking, and provider inference; no deployment can be promised to cost $0.
