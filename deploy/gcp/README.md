# Google Cloud Run deployment

This setup deploys an IAM-authenticated, request-based Cloud Run service that can scale to zero, plus a separate Cloud Run Job for tests. The API uploads each task's bounded file manifest to a private Cloud Storage bucket, invokes the job through the Cloud Run Jobs API, and waits for a result object. The Job has no HTTP listener or ingress. It enables the Cloud Run sandbox launcher so generated tests run with outbound networking blocked and cannot access the parent environment or metadata credentials. The parent job process uses its narrowly scoped service account only to read/write the job's GCS objects.

Cloud Run sandboxes are currently a **Preview** feature and the sample Job is marked `BETA`. Check your region/project eligibility before deploying. Do not remove `sandboxLauncher: true` or enable sandbox egress to work around availability or permission errors; use the local Docker Compose worker if Preview is unavailable.

## Current platform constraints

- Cloud Run Jobs must exit on completion; they do not serve requests. A task timeout can be configured up to 168 hours (7 days) under the current docs. This sample chooses 120 seconds and one task, with no retries.
- Cloud Run service requests have a configurable timeout (up to 60 minutes); the sample uses 15 minutes. Keep it longer than model generation plus the job wait.
- Cloud Run container filesystem writes are ephemeral and consume instance memory; this deployment uses Cloud Storage for handoff instead.
- Cloud Run sandboxes share the parent Job's CPU and memory. The sample keeps the job to one task and sets bounded CPU, memory, and timeout values; keep generated workloads small.
- The Cloud Run free tier is aggregated across projects in a billing account, resets monthly, and differs by service/job billing mode and region. See [Cloud Run pricing](https://cloud.google.com/run/pricing) and [task timeout docs](https://cloud.google.com/run/docs/configuring/task-timeout). These facts can change; recheck before deploying.

## Prerequisites and least-privilege setup

Set the project and region in PowerShell, then enable required APIs:

```powershell
$PROJECT_ID = "your-project-id"
$REGION = "us-central1"
gcloud config set project $PROJECT_ID
gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com storage.googleapis.com secretmanager.googleapis.com
```

Create a Docker Artifact Registry repository, a private artifact bucket, two service accounts, and the required API key secret. If enabling GitHub App publishing, also create a `github-app-private-key` secret. Use unique names if these already exist:

```powershell
gcloud artifacts repositories create agent-team --repository-format=docker --location=$REGION
gcloud storage buckets create "gs://$PROJECT_ID-agent-team-artifacts" --location=$REGION --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update "gs://$PROJECT_ID-agent-team-artifacts" --lifecycle-file=deploy/gcp/artifact-lifecycle.json
gcloud iam service-accounts create engineering-api
gcloud iam service-accounts create engineering-worker
gcloud secrets create llm-api-key --replication-policy=automatic
gcloud secrets versions add llm-api-key --data-file=llm-api-key.txt
# Optional GitHub App integration:
gcloud secrets create github-app-private-key --replication-policy=automatic
gcloud secrets versions add github-app-private-key --data-file=github-app-private-key.pem
```

`llm-api-key.txt` is a local secret file; never commit it. The sample pins secret version `1`; update the service YAML when rotating the key. The API identity invokes the named job with per-execution object-URI overrides and accesses the private bucket. The worker identity accesses the bucket but cannot invoke jobs. The API identity may read the model key secret:

```powershell
$API_SA = "engineering-api@$PROJECT_ID.iam.gserviceaccount.com"
$WORKER_SA = "engineering-worker@$PROJECT_ID.iam.gserviceaccount.com"
gcloud iam roles create engineering_worker_executor --project=$PROJECT_ID --title="Engineering worker job executor" --description="Run the engineering worker with per-execution overrides" --permissions=run.jobs.run,run.jobs.runWithOverrides --stage=GA
gcloud storage buckets add-iam-policy-binding "gs://$PROJECT_ID-agent-team-artifacts" --member="serviceAccount:$API_SA" --role=roles/storage.objectUser
gcloud storage buckets add-iam-policy-binding "gs://$PROJECT_ID-agent-team-artifacts" --member="serviceAccount:$WORKER_SA" --role=roles/storage.objectUser
gcloud secrets add-iam-policy-binding llm-api-key --member="serviceAccount:$API_SA" --role=roles/secretmanager.secretAccessor
# Optional if using GitHub App:
gcloud secrets add-iam-policy-binding github-app-private-key --member="serviceAccount:$API_SA" --role=roles/secretmanager.secretAccessor
```

Build both images from the repository root:

```powershell
$API_IMAGE = "$REGION-docker.pkg.dev/$PROJECT_ID/agent-team/api:latest"
$WORKER_IMAGE = "$REGION-docker.pkg.dev/$PROJECT_ID/agent-team/worker:latest"
gcloud builds submit --tag $API_IMAGE --file Dockerfile .
gcloud builds submit --tag $WORKER_IMAGE --file worker/Dockerfile .
```

Edit `worker-job.yaml` and `service.yaml`: replace the project, region, bucket, and image placeholders; choose an OpenAI-compatible endpoint/model; confirm the secret names. The worker image includes a pinned Semgrep CLI and a checked-in local ruleset, so analysis does not fetch rules or need worker egress. To enable private GitHub imports and draft PRs, create and install a GitHub App with only Contents read/write and Pull requests read/write permissions, then add the App ID, installation ID, and Secret Manager key reference to the service container's environment. Keep those settings out of version control; see [GitHub App setup](../../docs/github-app.md). The default local Ollama endpoint is not reachable by Cloud Run. If the model provider charges for inference, that charge is separate from Cloud Run.

Deploy the Job before the service:

```powershell
gcloud run jobs replace deploy/gcp/worker-job.yaml --region=$REGION
gcloud run jobs add-iam-policy-binding engineering-worker --region=$REGION --member="serviceAccount:$API_SA" --role="projects/$PROJECT_ID/roles/engineering_worker_executor"
gcloud run services replace deploy/gcp/service.yaml --region=$REGION
gcloud run services add-iam-policy-binding agent-engineering-api --region=$REGION --member="user:YOUR_GOOGLE_ACCOUNT_EMAIL" --role=roles/run.invoker
```

Grant the deploying principal `roles/iam.serviceAccountUser` on both service accounts before deploying if it does not already have it. Do not bind the service to `allUsers`. IAM-authenticated browser/API invocation can be done through `gcloud run services proxy agent-engineering-api --region=$REGION --port=8080`, then open `http://localhost:8080`.

## Cost and operations guardrails

- Keep service minimum instances at zero, service maximum instances low, job task count and parallelism at one, retries at zero, and CPU/memory/timeouts bounded.
- Add a billing budget and alerts. They notify but do not stop usage. Cloud Run free allowances are shared at billing-account scope and vary by region/billing mode; Storage, Artifact Registry, networking, logs, quotas, and other projects may add costs. Paid model inference is additional.
- The sample deletes task/result objects after one day through a bucket lifecycle rule. Verify it is applied and monitor bucket use.
- Watch Cloud Run logs and job failures. `WORKER_TIMEOUT_SECONDS` must remain greater than job startup plus execution time and less than the service request timeout.
- If you need stricter egress controls for the API, use Direct VPC egress and firewall/egress policy appropriate to the model endpoint and Google APIs. Sandboxed tests have no egress by default; do not broaden their permissions.

Official references: [Cloud Run pricing](https://cloud.google.com/run/pricing), [Cloud Run job task timeout](https://cloud.google.com/run/docs/configuring/task-timeout), [Cloud Run container contract](https://cloud.google.com/run/docs/container-contract), [Run jobs programmatically](https://cloud.google.com/run/docs/execute/jobs), [Cloud Run sandboxes for jobs](https://cloud.google.com/run/docs/configuring/jobs/sandboxes), [sandbox code execution](https://cloud.google.com/run/docs/code-execution).
