# Security notes

This is a prototype for code generation and test execution. Treat user prompts, model output, generated files, test code, and LLM endpoints as untrusted. Do not send secrets, personal data, production data, or sensitive source code through the demo.

## Isolation in this MVP

- The API and test worker are separate containers. The worker runs as a non-root user, with a read-only root filesystem, a bounded `/tmp`, dropped capabilities, `no-new-privileges`, CPU/memory/PID limits, and no Docker socket or privileged mode.
- Compose keeps the worker on an internal Docker network. Test and scanner processes run with a sanitized environment and a Linux seccomp filter that denies network sockets and network operations while permitting local socket pairs for subprocess coordination. Pytest also has CPU-time, output-file-size, open-file, process-count, and address-space limits; Semgrep has a 30-second timeout and an output-file-size limit, while container limits bound its CPU, memory, and process use.
- The worker accepts only bounded file manifests and always invokes `python -m pytest`; it does not accept a shell command, install dependencies, or run the application as a service.
- After tests, the worker runs a pinned Semgrep CLI using only the repository's local rules. The scan has no network access and a fixed timeout; findings are advisory and scanner errors are shown separately, never presented as a clean scan.
- ZIP uploads are size/file-count/expanded-size bounded, reject path traversal, duplicate paths, links, encrypted entries, binary/non-UTF-8 files, and common secret paths, and skip repository metadata and generated dependency/build folders. Project workspaces are deleted after each run.
- Repository file content is still passed to the LLM when agents inspect it; file screening cannot eliminate prompt injection. Treat uploads as untrusted input and do not upload private code or secrets.
- Repository URL import supports `github.com` and `gitlab.com` only. Anonymous public imports use fixed HTTPS provider APIs; GitHub App installation tokens can optionally grant access to specific private GitHub repositories. Tokens are short-lived, scoped to one repository, and request only Contents-write and Pull requests-write permissions (GitHub also requires Metadata read). Archive redirects are restricted to `codeload.github.com` and App tokens are never forwarded to that host.
- Publishing creates a new `agent-engineering/*` branch and a draft PR against the captured base branch. The service verifies that the base branch has not moved since import, and never updates the base ref or merges the PR. Install the App only on repositories where you trust this service to create branches and pull requests.
- The GCP worker is a separate Cloud Run Job with no ingress. Its service account should have access only to the artifact bucket. The job enables Cloud Run's Preview sandbox launcher; each generated test run executes in an ephemeral Cloud Run sandbox with outbound traffic blocked and no access to the parent environment or metadata credentials.
- The service and worker have explicit resource limits. The API's model provider still requires outbound access and may incur independent costs.

These controls reduce risk; they do not make arbitrary generated code safe. Cloud Run sandboxes are Preview and share the Job's CPU/memory allocation; confirm availability and limits in your region before deployment. Do not remove the sandbox launcher or enable egress to work around failures. A container/job alone is not a substitute for a reviewed, hardened multi-tenant sandbox. The worker parent process handles task data and, in Cloud Run, uses a scoped service identity for GCS. Keep that identity narrowly scoped and use a dedicated bucket with lifecycle cleanup.

## Before production

1. Require authenticated access to the control service. Cloud Run should remain IAM-authenticated; do not grant `allUsers` `roles/run.invoker`. For local use, keep the published port bound to `127.0.0.1`.
2. Use dedicated service accounts and a dedicated private GCS bucket. Grant the API only Cloud Run Job invocation, bucket object access, and the specific Secret Manager secrets it needs. Grant the worker only access to its artifact bucket. If enabling GitHub publishing, keep the App private key in Secret Manager.
3. Add quotas/rate limits and request-level authorization before multiple users share the service. Add request size, concurrency, and retention policies appropriate to your workload.
4. Configure billing budgets/alerts and storage lifecycle deletion. Budgets alert; they are not a hard spend cap. Verify current prices, free-tier allowances, quotas, and regional availability before deploying.
5. Pin/review dependency and base-image updates, scan images, and review generated patches before using them. Semgrep's small local ruleset is not a full SAST or dependency scanner; add dedicated dependency and secret scanning before production. Never automatically merge or deploy agent output.

Report security issues privately to the repository owner rather than opening a public issue with exploit details.
