# Cloudflare Workers Free setup

This replaces the optional Google Cloud Run API gateway. It does not move or run either scanner.

## Architecture

- GitHub Pages hosts the dashboard.
- This TypeScript Cloudflare Worker is a small API gateway for login, scan dispatch and workflow status.
- GitHub Actions continue to run the existing independent workflows:
  - NSE V8: `.github/workflows/nse-test-scheduled.yml`
  - ECMS: `.github/workflows/ecms-volume-gainers-shadow.yml`
- The existing publisher continues writing separate NSE V8 and ECMS data to the `dashboard-data` branch.
- The Worker stores no market data and does not run Python scanner code.

## Free-plan notes

Cloudflare Workers Free currently includes 100,000 requests/day, 10 ms CPU time per invocation and 128 MB memory. This is ample for one person's normal dashboard usage, but it is not an unlimited SLA. Requests that exceed Free limits may fail until the quota resets. Check current limits here:
https://developers.cloudflare.com/workers/platform/limits/

No Cloudflare paid plan is required for this design. Do not enable paid add-ons or upgrade prompts.

## One-time setup (mobile-friendly GitHub connection)

1. Open https://dash.cloudflare.com/ and create/sign in to a free Cloudflare account.
2. Go to **Workers & Pages** → **Create application** → **GitHub**. Authorize Cloudflare's GitHub App if asked.
3. Select repository **digitalmf78-pixel/AI-Trading-Bot**.
4. Set the Worker name to exactly **nse-research-api** (it must match `wrangler.toml`).
5. Set production branch to **main** and root directory to the repository root (`/`).
6. Build command: `npm run build`
7. Deploy command: `npm run deploy`
8. In **Settings → Builds**, set build watch paths to only `workers/api/**`, `wrangler.toml`, `package.json`, and `tsconfig.json`. This avoids rebuilding the API whenever scanner/data files change. Disable Preview Builds if you do not need preview deployments.
9. Save and deploy. Cloudflare Workers Builds will build and deploy the Worker from the GitHub repository on matching pushes to `main`. No Docker, Cloud Run, Google billing account or manually created Cloudflare API token is required for the Git integration's default setup.
10. Open the deployed Worker → **Settings → Variables and Secrets**. Add these as **Secrets** (not plain text):
   - `GITHUB_TOKEN`: fine-grained GitHub PAT restricted to `digitalmf78-pixel/AI-Trading-Bot`, with **Actions: Read and write** and Metadata read-only. Do not grant Contents write or Administration.
   - `ADMIN_PASSCODE`: a unique random password of at least 12 characters.
   - `SESSION_SECRET`: a separate random secret of at least 32 characters.
11. Confirm these plain-text variables exist (they are also in `wrangler.toml`):
   - `APP_ORIGIN` = `https://digitalmf78-pixel.github.io`
   - `GITHUB_OWNER` = `digitalmf78-pixel`
   - `GITHUB_REPOSITORY_NAME` = `AI-Trading-Bot`
12. Save the secrets. If Cloudflare prompts for a redeploy, deploy the latest version.
13. Copy the Worker URL. It should look like `https://nse-research-api.<your-subdomain>.workers.dev`.
14. Test `https://YOUR-WORKER-URL/api/health`. It should return `status: ok`, `github_configured: true`, and `auth_configured: true`.
15. Update `assets/backend-config.js` on GitHub `main` with the Worker URL (no trailing slash). The dashboard publisher deploys the updated Pages site.

Official Cloudflare Git connection guide:
https://developers.cloudflare.com/workers/ci-cd/builds/

## Local deployment (optional)

If you have a computer with Node.js:
- `npm install`
- `npm run dev` for local Wrangler development
- `npm run deploy` to deploy using your Cloudflare login
- `wrangler secret put GITHUB_TOKEN`
- `wrangler secret put ADMIN_PASSCODE`
- `wrangler secret put SESSION_SECRET`

Secrets must never be committed to Git, pasted into ChatGPT, or put in `wrangler.toml`.

## API endpoints

- `GET /api/health`: configuration health only.
- `POST /api/auth/login`: checks the admin passcode and issues a signed 30-minute session.
- `POST /api/scans/nse-v8`: dispatches the NSE V8 EOD workflow on `main`.
- `POST /api/scans/ecms`: dispatches the independent ECMS workflow on `main`.
- `GET /api/scans/runs?system=nse-v8|ecms`: returns recent GitHub workflow run status.

A successful dispatch response means GitHub accepted the request, not that the scan completed. The dashboard checks run status after dispatch and published market data remains on the existing dashboard-data branch.

## Security notes

- GitHub token stays in a Cloudflare Worker Secret and is never sent to the browser.
- Browser sessions expire after 30 minutes.
- The Worker enforces the exact GitHub Pages origin for browser CORS.
- Login throttling is best-effort per Worker isolate; Cloudflare may recycle isolates, so it is not a globally persistent lockout mechanism. Use a long, unique admin passcode and keep the Worker URL private.
- Revoke the GitHub PAT immediately if it is exposed.
