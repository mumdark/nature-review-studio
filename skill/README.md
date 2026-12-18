# nature-review-studio (V1.4.2)

> **中文名：Nature_ReviewStudio 多视角高水平审稿与回复蒸馏系统**

V1.4.0 establishes a strict **two-file deliverable**:

- One editable Word file (.docx) and one clean Markdown file (.md).
- Both outputs share the same base name and substantive content.
- Edit letter with a **revision-level banner** is the first content section.
- Per-reviewer sections follow a strict **Overall + Major + Minor** structure.
- A single **Cross-review consensus** block; **no divergence / severity escalation / decision-hint** in the file.
- A **revision task table** at the end.
- **No preamble, no compliance note, no coverage note, no claim-evidence map dump, no critic-flag block** — those are internal-only.
- Output language follows the user's prompt language (Chinese / English auto-detect).
- `.docx` rendering is done by `scripts/render_review_docx.py` in the selected release.

## Version selection

Before each review, response, or knowledge-ingestion task, follow
[version selection](references/upstream-sync.md) to check GitHub `main` once and
select a complete repository snapshot. Keep one version for a batch or combined
task, honor pinned versions and offline work, and use the last complete local
version if synchronization fails. The installed entry and bundled release remain
available as the fallback. The `update` interface below continues to ingest PRF
material into the knowledge base.

## File layout

```
<release-root>/
├── skill/
│   ├── SKILL.md              # entry point + contract
│   ├── README.md             # this file
│   └── references/
│       ├── upstream-sync.md  # version selection + fallback
│       ├── workflow.md       # entry detection + orchestration
│       ├── review-axes.md    # 12 concern axes + per-reviewer output structure
│       ├── response-axes.md  # 21 response strategies + 8 status taxonomy
│       ├── adversarial-checklist.md  # internal QA only
│       ├── source-basis.md   # bundled knowledge + extension commands
│       └── render-docx.md    # docx payload schema + CLI
├── .release-manifest.json    # runtime resource checksums
├── scripts/                  # sync_upstream.py, renderers, pipeline and dependencies
├── knowledge/                # four bundled JSON files; no full cases.jsonl
└── install.ps1
```

## Three entries

| Entry | Trigger | Output file shape |
|---|---|---|
| `review` | "审稿", "review", "Nature-style review", "multi-perspective review" | `review_<case>_<YYYYMMDD>.docx` + `.md` |
| `respond` | "回复", "response", "rebuttal", "逐条回复", "point-by-point" | `respond_<case>_<YYYYMMDD>.docx` + `.md` |
| `update` | "入库", "蒸馏", "更新知识库", "ingest PRF" | (no docx; offline pipeline) |

## How Codex uses this skill

1. Select the skill version once, then route the user's request to an interface.
2. Read references, scripts, and bundled knowledge from the selected release.
3. For review or response, run the silent adversarial check and hand a JSON payload
   to the renderer with the selected release root as the invocation's `NRS_ROOT`.
4. Pass an absolute project `--out`; the renderer emits one `.docx` and one
   same-stem `.md` outside the installed skill and version cache.
5. Report both paths. The ingestion interface writes new knowledge snapshots in
   the user's project instead.

## Re-install the skill

From the project root:

```powershell
powershell -ExecutionPolicy Bypass -File ./install.ps1
```

The script:

1. Verifies the release manifest, then backs up any previous install (timestamped).
2. Copies `skill/` to the Codex global skills folder.
3. Records the bundled release root in `.nrs_root`; keep that release directory.
4. Verifies SKILL.md frontmatter and all 7 references are present.
5. Prints `[ok] Installed nature-review-studio v1.4.2 ...`.

## Script commands

Set `NRS_ROOT` to the selected release root for each invocation. Use absolute
paths for project inputs and outputs; commands below use placeholders.

```bash
python "<selected-release-root>/scripts/render_review_docx.py" \
  --payload <payload.json> --out <project-root>/build/output/review.docx

python "<selected-release-root>/scripts/run_pipeline.py" \
  --input <PRF-folder> --out <project-root>/build/snapshots/<new-snapshot> \
  --limit 50 --anonymize --quiet
```

Remove `--limit 50` to process all supplied PRF PDFs.

## Sample outputs

Bundled under the release's `output/` for inspection:

- `review_sample_en.docx` and `.md` — English review sample.
- `review_sample_zh.docx` and `.md` — Chinese review sample.
