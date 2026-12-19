# Select one Review release per task

Run the installed selector once before planning a review, response or knowledge ingestion. A batch or combined request shares the selection. Locate the bundle as the parent of `skill/` in a complete release. For a copied entry, read the absolute path in the plain-text `NRS_ROOT=` line of `.nrs_root` beside the installed `SKILL.md`. Use Python 3.9+ and absolute paths. Pass only version choices and paths to the selector.

```sh
python3 "<bundle>/scripts/sync_upstream.py" sync --skill-root "<installed-entry>" --json
```

Choose the arguments from the user's request.

| Request | Additional arguments | Behavior |
|---|---|---|
| Automatic | none | Query `refs/heads/main` of `https://github.com/mumdark/nature-review-studio.git` once with Git and a two-second lookup timeout. Follow its SHA, including rollbacks. |
| Exact version | `--version 1.4.2` | Resolve `v1.4.2` or `1.4.2` tags and require the same version in `SKILL.md`. Conflicting tags require an explicit SHA. |
| Exact commit | `--commit <40 hex digits>` | Use an exact verified bundle or cache match, fetching the commit on a miss. |
| Local release | `--snapshot <absolute-release-root>` | Use the specified local release directly. For the installed bundle, pass the bundle directory. |
| Offline | `--offline` | Select the last valid automatic choice, its predecessor or the bundle. Combine with `--version` or `--commit` to require an exact local match. Resolve ambiguity with a SHA or path. |

Explicit choices apply only to this task. Use at most one of `--version`, `--commit` and `--snapshot`. On nonzero exit, report the error and stop selection. Never substitute another version for a failed pin. On success, use the JSON `release_root` throughout. Read its `skill/SKILL.md` and references, skip any nested selection instructions and invoke its `scripts/` by absolute path. Set `NRS_ROOT` to that root for each invocation, taking precedence over inherited `NRS_ROOT` and legacy `NRL_ROOT`. Use the same root's `knowledge/` files. Briefly report a switch or `fallback_reason` in chat, outside the review deliverables.

The user temporary directory holds `nature-review-studio-upstream/snapshots/<sha>/root`. A staged Git checkout must match the requested SHA, pass Git object checks and contain the Review entry, referenced files, renderer pair, ingestion helpers and four knowledge JSON files. Verify SHA-256 hashes before reuse. Automatic activation atomically replaces `current.json` after validation and keeps the previous release. Lookup, download, validation and write failures use the verified active release, its predecessor or the verified bundle. Keep the cache separate from the manuscript project. `Nature_ReviewStudio.update` ingests PRFs and writes knowledge snapshots to the user's project.

## Release maintenance

After an intentional change to `skill/`, `scripts/` or bundled `knowledge/`, run `python3 scripts/sync_upstream.py create-manifest` at the release root and ship `.release-manifest.json`. Run `python3 scripts/sync_upstream.py verify-bundle` before installation. Use `create-manifest --commit <sha>` only when packaging an export of a known commit. A source tree without an established commit uses `null`. If `skill/.upstream-commit` is present it must match the manifest. Earlier releases without a selector use structural validation and acquire local hashes on first fetch. `cases.jsonl`, outputs and Python caches are excluded. SHA-256 detects changes relative to the supplied manifest. It does not authenticate the publisher.
