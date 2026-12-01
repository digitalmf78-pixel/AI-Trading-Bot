# Storage and Data Retention Policy

This policy applies to the NSE EOD scanner repository. It is designed to keep every individual committed or generated data file below 50 MiB without silently discarding research or scanner history.

## Hard file-size rule

- Hard maximum: **50 MiB per individual file** (50 × 1024 × 1024 bytes).
- CSV partition target: **25 MiB per part**, leaving headroom for later growth.
- Every partition set must include a JSON manifest with column names, part names, byte sizes, row counts, SHA-256 hashes, and a verified flag.
- A source CSV may be removed only after all parts have been written and re-read successfully and their combined row count and hashes have been verified.
- Arbitrary CSV files must not be split without updating their readers to consume the manifest and all parts.
- The repository storage guard must run before generated data is staged or committed. A failed guard blocks persistence; it must not delete data automatically.

## Retention classes

| Data | Policy | Reason |
|---|---|---|
| Price Bhavcopy | Latest 220 valid official trading sessions | Supports EOD rolling indicators and history checks |
| Raw NSE Delivery reports | Latest 200 valid official sessions | Supports Delivery backfill and historical validation |
| Derived Delivery A/B snapshot | Rolling 30 calendar days | Matches the A/B evaluation window; raw reports remain separate |
| Current fundamental master and verification evidence | Permanent | Current scanner inputs and source audit trail |
| Dated fundamental snapshots | Preserve for now; no automatic deletion | Existing code explicitly treats prior snapshots as retained history; compact/delta replacement must be implemented and validated before pruning |
| Raw official XBRL XML and parsed evidence | Preserve until evidence index, period coverage and re-fetch strategy are verified | Source evidence may be needed to re-audit financial metrics |
| Append-only signal history and outcomes | Permanent | Required for signal traceability and forward outcome evaluation |
| Temporary downloads, transient response cache and diagnostic logs | Candidate for 30-day TTL only after reader/dependency review | Rebuildable operational data |
| GitHub Actions cache | Rebuildable acceleration only; never the sole copy of required history | Cache eviction is outside repository retention guarantees |
| Official NSE XBRL XML samples | Preserve in the `nse-xbrl-evidence-archive` GitHub Release after archive publication; retain local copies until remote read-back verification | Fundamental verification and diagnostic audits may depend on original XML bytes and relative paths |

## Safe cleanup sequence

1. Inventory each file and directory, including ignored runtime cache directories.
2. Identify all writers and readers of each path.
3. Classify the data as permanent, rolling-session, TTL, or temporary.
4. Preview files that would expire; do not delete anything in preview mode.
5. Validate replacement data and source hashes before pruning.
6. Apply cleanup only to an explicitly approved retention class.
7. Run unit tests, scanner preflight, the 50 MiB storage guard, and a data-coverage audit.
8. Commit only after validation succeeds.

## CSV partition reader contract

Readers of partitioned CSV data must:
- Read every part listed in the manifest, not guess part filenames.
- Verify each part's SHA-256 and row count.
- Verify the same ordered header in every part.
- Verify the sum of part row counts equals the manifest total.
- Fail closed if a part is missing, corrupt, duplicated, or oversized.
- Keep the previous valid dataset until the replacement set has passed validation.

## Important current constraints

- data/bhavcopy/ remains ignored by Git, but the latest 220 validated official NSE Bhavcopy CSVs are stored as assets in the dedicated public GitHub Release `bhavcopy-archive`. Actions cache is only a rebuildable acceleration layer. The release manifest records each session date, byte size, row count, and SHA-256 hash. Older release assets and local cache copies may be pruned only after the replacement 220-session set has been uploaded and remotely verified.
- Delivery history is persisted separately and must not be shortened to 30 days.
- `data/cache/xbrl_samples/` is restored from the `nse-xbrl-evidence-archive` Release before the NSE scan when that Release exists. The archive manifest records original relative paths, per-XML byte sizes and SHA-256 hashes; compressed archive parts are capped at 40 MiB. The workflow also checks every non-empty `EvidenceFilePath`/`EvidenceSHA256` row against the restored XML cache before scanning and before archive publication; missing files or hash mismatches fail the workflow. The workflow reads the uploaded parts back and verifies them before treating publication as successful. The source cache is not pruned by this process.
- Fundamental dated snapshots are not safe to prune merely because they are called cache files.
- No cleanup process may delete permanent fundamentals, XBRL evidence, or signal history.

## Audited XBRL diagnostic and shareholding caches

The following cache paths were reviewed against their current readers and writers. They are **not approved for automatic deletion yet**:

| Path | Observed behavior | Retention decision |
|---|---|---|
| `data/cache/xbrl_period_pairs/` | Written by `nse_xbrl_ytd_cashflow_reconciliation.py` as URL-hash-named annual and 9M XML files. The module reads an existing file or downloads it again when absent. Its output is diagnostic/candidate-only and explicitly does not update Fundamental Cache or mark a metric VERIFIED. | Operationally rebuildable, but keep for now. No reliable per-file fetched-at/URL index or expiry audit exists; filesystem mtime alone is not an approved deletion basis. A future 30-day TTL requires a URL-to-file manifest, explicit fetched-at timestamps, dry-run inventory, and tests proving only this diagnostic cache is affected. |
| `data/cache/shareholding_xbrl/filing_index/` | Per-symbol JSON filing-index cache. `nse_shareholding.py` reuses a valid entry for up to 7 days, then refreshes it from the official NSE endpoint. | Treat as refreshable metadata, but do not prune automatically yet. Corrupt/stale entries are already bypassed and refreshed when the provider is available; outages can still prevent refresh. A future cleanup must preserve the latest known filing index for offline fallback or explicitly accept that limitation. |
| `data/cache/shareholding_xbrl/xbrl/` | Official NSE shareholding XML stored by a hash of the filing URL. Reused on later calls and parsed to produce shareholding metrics. | Preserve. The URL-to-hash mapping is not separately indexed, older filing URLs may no longer appear in the latest filing index, and no durable evidence manifest currently guarantees re-fetchability. Do not apply a blanket 30-day TTL. |

### Shareholding XBRL metadata provenance

- `shareholding_xbrl_cache.py` writes an atomic `data/cache/shareholding_xbrl/xbrl/metadata.json` sidecar after an official shareholding XML is downloaded or reused.
- Each URL-hash XML entry records the exact official NSE URL, symbol, filing period, byte count, SHA-256, first-seen, fetched-at, last-used timestamps, and fetch provenance.
- Only HTTPS URLs on `nsearchives.nseindia.in` are accepted, and the XML filename must match the URL hash.
- Cache hits preserve the original fetched-at timestamp; existing XML with no known download time remains explicitly unknown rather than using filesystem mtime.
- Corrupt/incompatible metadata fails closed. Verification reports legacy XML files that have no metadata mapping; these are retained and must be reviewed or mapped only when their actual source URL is known.
- The NSE workflow runs metadata verification and unit tests. This is provenance tracking only: no TTL, deletion, or pruning is enabled.
- The shareholding cache still requires a separate durable archive/remote read-back step before it can be treated as protected from Actions cache eviction.

### Conditions before enabling TTL for these paths

1. Add an atomic URL-to-file metadata index with original official URL, symbol, filing period, fetched-at timestamp, file size, and SHA-256; never derive source identity from the hash filename alone.
2. Add a read-only inventory/dry-run command that reports counts, sizes, ages, missing metadata, and proposed expirations. Unknown or malformed metadata must be retained and reported, not deleted.
3. Add tests for URL identity, file hash mismatch, stale index refresh, provider outage, and preservation of the newest filing XML per symbol.
4. Run dry-run in CI for multiple successful scheduled cycles and inspect the report before enabling deletion.
5. Only then consider a 30-day TTL for unreferenced diagnostic annual/9M pairs. Shareholding XML should remain retained until a verified replacement/archive strategy exists.

No cleanup was performed during this audit. The 30-day policy is not active for either path.

### Read-only XBRL cache inventory tooling

- `xbrl_cache_inventory.py` inventories only `data/cache/xbrl_period_pairs/` and `data/cache/shareholding_xbrl/`; it reports file counts, bytes, modification-time age hints, SHA-256 hashes, filing-index checked-at ages, and current URL-hash-to-XML matches.
- The report explicitly labels itself `READ_ONLY_DRY_RUN`, `deletion_performed=false`, and `ttl_enabled=false`. It does not refresh, move, rename, or delete cache files.
- Shareholding XML not referenced by the current index is flagged as a possible older filing and retained. Corrupt/missing index metadata is flagged for review and retained.
- Optional JSON report output must be outside both inventoried cache roots.
- CI runs the inventory test suite. No TTL cleanup is enabled by this tool.

- The scheduled/push workflow writes `outputs/xbrl_cache_inventory_report.json` and uploads it as a separate Actions artifact (30-day retention) only when generation succeeded. This artifact is an audit report, not the source-of-truth cache; the underlying cache retention rules remain unchanged.
- Inventory reports now label filing-index metadata as fresh within 7 days, stale over 7 days, invalid/missing, or future-dated. Stale entries are reported as refresh-on-next-symbol-lookup; the inventory itself remains read-only and never deletes them.

### Diagnostic annual/9M XBRL period-pair metadata

- `xbrl_period_pair_cache.py` writes an atomic `data/cache/xbrl_period_pairs/metadata.json` sidecar when the Q4 CFO candidate-only reconciliation uses a cache XML.
- It maps each URL-hash XML to the official NSE URL, symbol, filing type, period end, reporting basis, byte count, SHA-256, first-seen/last-used timestamps, and fetch provenance.
- Existing XML discovered before metadata was introduced is explicitly marked with unknown fetch time; filesystem mtime is not relabeled as fetch time.
- Corrupt or incompatible metadata fails closed and is not overwritten. URL/filename mismatch, path escape, or changed XML hash is rejected or flagged.
- The inventory verifies each manifest mapping and reports unmapped XML, manifest entries without a corresponding XML, and hash/size mismatches.
- This is diagnostic cache metadata only. No TTL or automatic deletion is enabled, and no Fundamental Cache value is promoted or verified by this process.


### Durable shareholding cache archive

- `shareholding_cache_archive.py` archives every regular file under `data/cache/shareholding_xbrl/`, including `filing_index/*.json`, `xbrl/*.xml`, and the XBRL metadata sidecar. It preserves relative paths and records each file's byte size and SHA-256, plus the compressed archive and part hashes.
- Archive parts are capped at 40 MiB. Symlinks, path traversal, missing/corrupt parts, changed file hashes, and empty source caches are rejected.
- The NSE workflow restores and verifies the `shareholding-xbrl-cache` GitHub Release before the scan when it exists. After a successful EOD scan, it builds the archive, uploads the parts and manifest, downloads them again, and verifies the read-back.
- Source cache files are never pruned by this process. GitHub Actions cache remains an acceleration/migration source, not the durable source of truth.
- A passing unit test does not prove the live NSE provider returned XML. The current verified inventory showed 79 filing-index JSON files but 0 cached shareholding XML files; the first non-empty archive will preserve the files actually present at publication time. No XML evidence should be claimed until the inventory confirms it.
