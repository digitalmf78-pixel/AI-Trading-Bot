# Cloud Run API setup

This is an optional, lightweight API gateway for the GitHub Pages dashboard. The scanners themselves continue to run in GitHub Actions. The API only authenticates the administrator and requests a workflow dispatch on the `main` branch.

## Architecture and boundaries

- NSE V8 continues to use `.github/workflows/nse-test-scheduled.yml`.
- ECMS continues to use `.github/workflows/ecms-volume-gainers-shadow.yml`.
- Each workflow retains its own scanner, caches, artifacts and publication namespace.
- Validated outputs continue to be published to the `dashboard-data` branch by the existing dashboard publisher.
- Cloud Run does not run the Python scanner and does not store market data.
- The Cloud Run container contains only the small TypeScript API; it does not copy scanner datasets into the image.
- The public Pages site never receives the GitHub token. A short-lived signed session token is held in browser session storage after passcode authentication.

## One-time Google Cloud setup

Cloud Run has a monthly free tier, but it is not an unlimited free service. A billing account is generally required. Build, registry, logging, network egress, Secret Manager usage and usage above the free tier may cost money. Set a billing budget and alerts before deploying; budget alerts are notifications, not a hard spending cap.

1. Create/select a Google Cloud project and enable Cloud Run, Cloud Build, Artifact Registry and Secret Manager.
2. Create a **fine-grained GitHub personal access token** for only `digitalmf78-pixel/AI-Trading-Bot`. Grant repository permissions:
   - Actions: Read and write
   - Metadata: Read-only (automatically included)
   Do not grant Contents write, Administration, Issues or other permissions.
3. Store these values as Secret Manager secrets; do not put them in Git or send them in chat:
   - `GITHUB_TOKEN`: the fine-grained token above
   - `ADMIN_PASSCODE`: a unique random passcode, at least 12 characters
   - `SESSION_SECRET`: a separate random secret, at least 32 characters
4. In Cloud Run, create a service named `nse-research-api` from this repository's `main` branch. Use the repository root Dockerfile.
5. Recommended low-idle configuration:
   - Region: `asia-south1` (Mumbai)
   - Request-based billing
   - Minimum instances: 0
   - Maximum instances: 1
   - CPU: 1 vCPU
   - Memory: 256 MiB
   - Allow unauthenticated invocation at the Cloud Run transport layer; the API itself requires the admin passcode and signed bearer session for scan actions.
6. Set ordinary environment variables:
   - `APP_ORIGIN=https://digitalmf78-pixel.github.io`
   - `GITHUB_OWNER=digitalmf78-pixel`
   - `GITHUB_REPOSITORY_NAME=AI-Trading-Bot`
7. Map the three Secret Manager secrets to environment variables with the same names: `GITHUB_TOKEN`, `ADMIN_PASSCODE`, `SESSION_SECRET`.
8. Deploy and copy the service's HTTPS URL. Check `https://YOUR-CLOUD-RUN-URL/api/health`; it should report `status: ok`, `github_configured: true` and `auth_configured: true`.

If the Pages site uses a custom domain, set `APP_ORIGIN` to that exact browser origin instead of the default GitHub Pages origin. Do not include a path or trailing slash.

## Connect the dashboard

1. Open `assets/backend-config.js` on the `main` branch.
2. Set `window.NSE_API_BASE_URL` to the Cloud Run HTTPS service origin, without a trailing slash.
3. Commit the change to `main`; the existing dashboard publishing workflow deploys the updated Pages UI.
4. Open the Pages site, choose **Run NSE V8 EOD** or **Run ECMS**, and enter the admin passcode. The browser receives only a short-lived session token; the GitHub token remains on Cloud Run.

## API behavior

- `GET /api/health`: non-sensitive configuration health.
- `POST /api/auth/login`: checks the admin passcode and returns a signed 30-minute session token. Login attempts are rate-limited per service instance.
- `POST /api/scans/nse-v8`: dispatches the NSE workflow on `main` with `scan_mode=EOD`.
- `POST /api/scans/ecms`: dispatches the independent ECMS workflow on `main`.
- `GET /api/scans/runs?system=nse-v8|ecms`: returns the five latest workflow runs for the requested system.

The API checks for an already-running workflow before dispatching. GitHub Actions concurrency remains the final safeguard. A successful API response means GitHub accepted the workflow dispatch; it does **not** mean the scan has completed. Use the dashboard's Refresh data button after the workflow finishes to load the published result.

## Cost and security controls

- Keep minimum instances at zero and maximum instances at one.
- Do not enable always-on CPU or minimum instances.
- Use request-based billing.
- Set a Google Cloud budget alert and review actual billing usage.
- Rotate the GitHub token and both application secrets if they are exposed.
- Never commit Cloud Run secrets, tokens, passcodes or generated credentials.
