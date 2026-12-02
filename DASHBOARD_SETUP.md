# Dashboard setup and operations

## One-time GitHub Pages setting

This repository is public and the dashboard is a static, read-only site.

1. Open https://github.com/digitalmf78-pixel/AI-Trading-Bot/settings/pages
2. Under **Build and deployment**, set **Source** to **GitHub Actions**.
3. Save the setting if GitHub displays a Save button.

The repository currently has no `gh-pages` branch and Pages was not enabled for an Actions deployment when the first dashboard workflow was checked. The deployment workflow therefore stops at `actions/configure-pages` until this one-time setting is made. No personal access token is needed when Pages is enabled in Settings.

## Data publication

- UI source and workflow code live on `main`.
- The `dashboard-data` branch is the persistent data-publication branch. The publisher changes only the `data/nse-v8/` and `data/ecms/` namespaces on that branch; only those two namespaces are copied into the public Pages site.
- `NSE Data Test` publishes only to `data/nse-v8/`.
- `ECMS NSE VOLUME GAINERS - AUTO ROUTED SCANS` publishes only to `data/ecms/`.
- A completed scan triggers the dashboard publisher. The publisher downloads only that run's workflow artifacts, validates the report contract, updates the matching namespace, and deploys the static site.
- A failed/skipped scan updates the run status but preserves the previous successful dataset and its original as-of date.
- Data history is capped at 200 workflow runs per system. Only the latest validated report files are retained per system.

## Privacy and safety

- NSE V8 data passes through the existing public-artifact redaction step before publication.
- The dashboard publisher uses explicit column allowlists; account position sizing and risk configuration are not included.
- ECMS research and NSE V8 production reports remain separate.
- The dashboard does not connect to brokers and cannot place or manage orders.
