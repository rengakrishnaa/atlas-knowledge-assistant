# Public Atlas demo

Share [Atlas](https://atlas-demo-162447781508.asia-south1.run.app) or its [evaluation dashboard](https://atlas-demo-162447781508.asia-south1.run.app/#evaluation). No sign-in is needed. Use synthetic questions only.

The showcase runs a separate FastAPI entry point with a small synthetic SQLite corpus. Exact benchmark questions replay labeled results. Other questions run BM25 and return excerpts. The image excludes the private app entry point, uploaded data, provider credentials and authentication routes. It cannot administer workspaces. The browser clears history on refresh. The service accepts no uploads. Use the authenticated deployment described in deploy.md for internal use.

## Operations

Service `atlas-demo` uses project `atlas-518205` in `asia-south1`, with 1 CPU, 512 MiB memory, 0 minimum and 1 maximum instance. The first request after inactivity may take longer. Cloud Run, logs, network traffic and registry storage can incur charges. Scaling limits do not cap the bill. Review billing and set an alert in the Cloud Console.

Build and check a new version using PowerShell from the repository root. The check script uses Playwright and Chrome on Windows. Use a new tag for each release.

```powershell
$image = "asia-south1-docker.pkg.dev/atlas-518205/atlas-demo/atlas:showcase-v2"
docker build -f Dockerfile.showcase -t $image .
docker run -d --rm --name atlas-preview -p 127.0.0.1:8091:8080 $image
uv run python scripts/showcase_check.py http://127.0.0.1:8091
docker stop atlas-preview
```

Only publish after the browser check succeeds. Use the isolated Docker credential helper configuration from the first deployment or configure Docker for this registry. Keep the service account free of project roles.

```powershell
$daemon = docker context inspect --format '{{.Endpoints.docker.Host}}'
docker --config .data/atlas-docker --host $daemon push $image
gcloud.cmd run deploy atlas-demo --image=$image --region=asia-south1 --project=atlas-518205 --max=1 --min=0 --max-instances=1 --service-account=atlas-showcase@atlas-518205.iam.gserviceaccount.com
uv run python scripts/showcase_check.py https://atlas-demo-162447781508.asia-south1.run.app
```

To stop public access, remove the `allUsers` Cloud Run Invoker binding from this service in the Cloud Console. Deleting the service will also remove the public URL. Stored images in the private Artifact Registry repository remain until deleted.
