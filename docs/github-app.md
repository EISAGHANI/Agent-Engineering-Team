# GitHub App: private repository access and draft PRs

The GitHub App integration is optional. Public GitHub and GitLab imports still work without it; the App adds private GitHub imports and a **Create draft PR** button after a run. It is designed for a single-owner/self-hosted deployment: every user who can invoke this app can request changes in any repository where the App is installed.

## Create and install the App

Create a GitHub App under your account or organization settings. Configure:

- **Repository permissions:** Contents: Read and write; Pull requests: Read and write; Metadata: Read-only (required).
- **Webhook:** not required by this MVP.
- Install it only on repositories you intend this service to modify. Record the App ID, installation ID, and generate/download a private key.

The service requests a one-hour installation token scoped to the selected repository, with only `contents: write` and `pull_requests: write`. Do not enable organization-wide installation unless the service is appropriately access-controlled.

## Local configuration

Set these in `.env` (which is gitignored):

```dotenv
GITHUB_APP_ID=123456
GITHUB_APP_INSTALLATION_ID=987654
GITHUB_APP_PRIVATE_KEY=-----BEGIN RSA PRIVATE KEY-----\n...key contents...\n-----END RSA PRIVATE KEY-----\n
```

Keep the PEM newlines encoded as literal `\n` characters in `.env`; the service expands them when signing App JWTs. Never put the key in prompts, source files, images, or logs. Restart Compose after changing it.

Import a GitHub repository through the UI. If the App is installed with the required permissions, private repositories are accessible too. After the run, review the diff and QA report, then click **Create draft PR**. The service checks that the original base branch SHA is unchanged, creates a uniquely named `agent-engineering/*` branch, writes the result tree, and opens a draft PR. It never writes to the base branch, merges, or publishes a PR for ZIP/GitLab sources.

## Google Cloud

For Cloud Run, store the PEM value in Secret Manager rather than a deployment env file. Grant the API service account `roles/secretmanager.secretAccessor` on only this secret. Add `GITHUB_APP_ID` and `GITHUB_APP_INSTALLATION_ID` to the service configuration and reference the PEM secret as `GITHUB_APP_PRIVATE_KEY`. Redeploy after updating a key. Restrict service invocation with Cloud Run IAM; the App is a server-side installation identity, not per-user authorization.

To disable the feature, unset any of the three `GITHUB_APP_*` settings. Public repo import and ZIP uploads remain available.
