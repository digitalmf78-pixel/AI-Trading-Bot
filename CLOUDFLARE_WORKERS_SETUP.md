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

Cloudflare Workers Free currently includes a daily request allowance (100,000 requests/day) and a CPU-time limit per invocation. This is ample for a single-user dashboard under normal light use, but it is not an unlimited SLA. Requests that exceed Free limits may fail until the quota resets. Review the current terms before deployment:
https://developers.cloudflare.com/workers/platform/pricing/

No Cloudflare paid plan is required for this design. Do not enable paid add-ons or upgrade prompts.

## One-time setup

1. Create/sign in to a Cloudflare account: https://dash.cloudflare.com/
2. Open **Workers & Pages** → **Create** → **Worker**. Name it `nse-research-api`.
3. Deploy the initial Worker once (the dashboard editor can deploy a temporary starter; the next step replaces it with this repository's code).
4. Recommended: use the mobile browser's desktop-site option if the Cloudflare editor is difficult on mobile.
5. In the Worker, open **Settings → Variables and Secrets** and add these as **Secrets**, not plain text variables:
   - `GITHUB_TOKEN`: fine-grained GitHub PAT restricted to `digitalmf78-pixel/AI-Trading-Bot`, with **Actions: Read and write** and Metadata read-only. Do not grant Contents write or Administration.
   - `ADMIN_PASSCODE`: a unique random password of at least 12 characters.
   - `SESSION_SECRET`: a separate random secret of at least 32 characters.
6. Add these plain-text variables:
   - `APP_ORIGIN` = `https://digitalmf78-pixel.github.io`
   - `GITHUB_OWNER` = `digitalmf78-pixel`
   - `GITHUB_REPOSITORY_NAME` = `AI-Trading-Bot`
7. In the Worker editor, replace the starter code with the contents of `workers/api/src/index.ts`, then **Save and Deploy**.
8. Copy the Worker URL. It should look like `https://nse-research-api.<your-subdomain>.workers.dev`.
9. Test `https://YOUR-WORKER-URL/api/health`. It should return `status: ok`, `github_configured: true`, and `auth_configured: true`.
10. Update `assets/backend-config.js` on GitHub `main` with the Worker URL (no trailing slash). The dashboard publisher deploys the updated Pages site.

## Local / GitHub deployment (optional)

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
