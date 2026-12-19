# Source basis — what the skill has actually learned

> **V1.2.0 changes**: The production knowledge snapshot expands from the 50-case baseline to all 1287 local Nature PRF PDFs, with anonymization audit, SHA256 provenance, and distilled axis/method/severity indexes.

This document is the **provenance record** for the skill. It enumerates exactly
what data is used to build the knowledge base, what is in scope, and what is
out of scope.

## 1. Bundled knowledge and optional offline corpus

Use `knowledge/` from the release chosen by [version selection](upstream-sync.md).
The release includes four aggregate and provenance files:

```
knowledge/index_axes.json          canonical concern-axis frequencies and mappings
knowledge/index_methods.json       method-family frequencies
knowledge/index_severity.json      severity distributions by concern axis
knowledge/snap_full_v1.2.json       1287-case count and source SHA256 metadata
```

The full `cases.jsonl` and its `manifest.tsv` are not bundled. Similar-case
retrieval and full-corpus audits need a separately supplied local corpus; if none
is available, use the bundled aggregates and references without claiming that
historical cases were retrieved. User-ingested snapshots stay in the user's
project and are not replaced by a skill-version switch.

Each row in an optional `cases.jsonl` is a structured Case with:

```json
{
  "case_id": "<sha1(folder+name)[:10]>",
  "source_pdf": "<absolute path>",
  "corresponding": "[REDACTED]",
  "open_access": true,
  "review_rounds": [
    {"round_id": "R0", "version": 0, "reviewer_reports": [
        {"referee": "#1",
         "sub_comments": [{"sub_label": "1", "text": "...", "concern_labels": ["clinical", "writing"]}]}
    ]}
  ],
  "author_responses": [
    {"referee": "Reply to reviewer 1", "para_index": 0,
     "text": "...", "response_labels": ["added_analysis", "thank_reviewer", "undertook_revision"]}
  ],
  "doi": "",
  "journal": "Nature"
}
```

The skill uses **only** aggregations over the snapshot, never verbatim sentences
copied into the docx.

## 2. What's in scope

| Concept | In scope? | Notes |
|---|---|---|
| Concern categories (12) | yes | hard-coded in `review-axes.md §A` |
| Strategy categories (21) | yes | hard-coded in `response-axes.md §A` |
| Failure-mode categories (10) | yes | hard-coded in `response-axes.md §E` (internal use) |
| Field ontology (`wet-lab`, `clinical`, `imaging`, `ML`, …) | yes | |
| Reply patterns (10) | yes | |
| Severity calibration | yes | majority vote over the snapshot |
| Verbatim sentences from PRF | NO | never copied into docx output |
| Names / emails / DOIs / grant numbers | NO | stripped before storage |
| Predicted Nature decision | NO | only the bounded band is allowed |
| Specific Nature editor / journal style | NO | only abstract patterns used |

## 3. Building or extending the snapshot

Use the selected release's scripts with its root as the invocation's `NRS_ROOT`.
Keep input PDFs and new snapshots in the user's project, outside the installed
skill and version cache. Use absolute input and output paths:

```bash
python "<selected-release-root>/scripts/run_pipeline.py" \
  --input <project-root>/PDFs/Nature/2025 \
  --out <project-root>/build/snapshots/snap_YYYYMMDD \
  --anonymize \
  --doi-catalog <project-root>/Nature_catalog.tsv
```

For incremental updates:

```bash
python "<selected-release-root>/scripts/run_pipeline.py" \
  --input <project-root>/PDFs/Nature/2026 \
  --out <project-root>/build/snapshots/snap_YYYYMMDD_v2 \
  --anonymize \
  --doi-catalog <project-root>/Nature_Communications_catalog.tsv
```

then run the snapshot diff (added in V1.2) to merge into the active snapshot.

The same pipeline processes the full supplied folder when `--limit` is omitted.

## 4. Adversarial snapshot validation

Every snapshot must pass:

- `tests/test_no_identifiers.py` — no names/emails/DOIs in the case file
- `tests/test_round_consistency.py` — round_ids are monotonic and non-decreasing
- `tests/test_rebuttal_pairs.py` — each rebuttal paragraph is anchored to a reviewer comment

Release tests live under `tests/` at the selected release root. Use corpus
validation checks only when the optional corpus and applicable tests are present;
do not report an unavailable check as passed.

## 5. Out of scope (current V1.1.0)

- The full 1287-PDF batch distillation (compute-bound; expected ~30–60 min on
  a single CPU). To run now, drop `--limit 50`.
- Predicted-Nature-decision modelling.
- Multi-modal reviewer identity resolution across rounds.
- Live rerank against reviewer histories.

## 6. Maintenance checklist

- [ ] On every snapshot: re-run identifier-leak tests.
- [ ] On every snapshot: re-run round-consistency tests.
- [ ] On every snapshot: re-run rebuttal-pair tests.
- [ ] On user request: full snapshot diff with previous stable.
- [ ] On user request: export aggregate patterns only (no original sentences).
