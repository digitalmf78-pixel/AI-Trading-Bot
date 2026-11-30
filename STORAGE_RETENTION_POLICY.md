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
