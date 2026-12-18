#!/usr/bin/env python3
"""Resolve, validate, cache, and activate a nature-review-studio release.

The command uses Git for immutable commit retrieval and Python's standard
library for validation and cache state. It never reads manuscript inputs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from uuid import uuid4
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple


SKILL_NAME = "nature-review-studio"
REPOSITORY_URL = "https://github.com/mumdark/nature-review-studio.git"
CACHE_NAME = "nature-review-studio-upstream"
CURRENT_SCHEMA = 1
MANIFEST_SCHEMA = 1
RELEASE_MANIFEST_NAME = ".release-manifest.json"
CACHE_MANIFEST_NAME = "manifest.json"
COMMIT_MARKER_NAME = ".upstream-commit"

KNOWLEDGE_FILES = (
    "knowledge/index_axes.json",
    "knowledge/index_methods.json",
    "knowledge/index_severity.json",
    "knowledge/snap_full_v1.2.json",
)

BASE_REFERENCES = (
    "references/workflow.md",
    "references/review-axes.md",
    "references/response-axes.md",
    "references/adversarial-checklist.md",
    "references/source-basis.md",
    "references/render-docx.md",
)

INTERFACE_FILES = {
    "review": (
        "scripts/render_review_docx.py",
        "scripts/render_review_md.py",
        "scripts/python_docx/docx/__init__.py",
        "scripts/python_docx/lxml/__init__.py",
    ),
    "respond": (
        "scripts/render_review_docx.py",
        "scripts/render_review_md.py",
        "scripts/python_docx/docx/__init__.py",
        "scripts/python_docx/lxml/__init__.py",
    ),
    "update": (
        "scripts/run_pipeline.py",
        "scripts/pdf_reader.py",
        "scripts/segmenter.py",
        "scripts/distill_units.py",
        "scripts/anonymize.py",
        "scripts/io_utils.py",
        "scripts/extract_concerns.py",
        "scripts/diff_snapshots.py",
        "scripts/package_snapshot.py",
    ),
}

SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
VERSION_RE = re.compile(r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}"
                        r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?", re.ASCII)
ERRORS = (OSError, UnicodeError, ValueError, RuntimeError)


class SyncError(RuntimeError):
    """A user-actionable version selection or validation error."""


@dataclass
class Release:
    root: Path
    skill_root: Path
    version: str
    manifest: Optional[dict] = None


@dataclass
class Target:
    commit: str
    ref: str
    version: Optional[str] = None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def files_fingerprint(files: Dict[str, str]) -> str:
    return hashlib.sha256(_canonical_json(files)).hexdigest()


def release_file_hashes(root: Path) -> Dict[str, str]:
    """Hash runtime resources only. Project inputs and generated outputs are separate."""
    result = {}
    for directory in ("skill", "scripts", "knowledge"):
        base = root / directory
        if base.is_symlink() or not base.is_dir():
            raise SyncError(f"Invalid release directory: {base}")
        for path in base.rglob("*"):
            relative = path.relative_to(root)
            if path.is_symlink():
                raise SyncError(f"Symlink in release: {relative}")
            if "__pycache__" in relative.parts or path.suffix in {".pyc", ".pyo"}:
                continue
            if path.name in {".DS_Store", ".nrs_root", COMMIT_MARKER_NAME, "cases.jsonl", "manifest.tsv"}:
                continue
            if path.is_file():
                result[relative.as_posix()] = sha256_file(path)
    return result


def _read_skill_metadata(skill_file: Path) -> Tuple[str, str, str]:
    try:
        text = skill_file.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise SyncError("Cannot read {}: {}".format(skill_file, exc)) from exc
    match = re.match(r"^---\s*\n(.*?)\n---(?:\s|$)", text, flags=re.DOTALL)
    if not match:
        raise SyncError("{} has no valid YAML frontmatter".format(skill_file))
    frontmatter = match.group(1)
    name_match = re.search(r"^name:\s*[\"']?([^\s\"']+)", frontmatter, flags=re.MULTILINE)
    if not name_match:
        raise SyncError("{} frontmatter has no skill name".format(skill_file))
    metadata_match = re.search(r"^metadata:\s*\n(?P<body>(?:^[ \t]+.*\n?)*)", frontmatter, flags=re.MULTILINE)
    version_match = None
    if metadata_match:
        version_match = re.search(r"^[ \t]+version:\s*[\"']?([^\s\"']+)", metadata_match.group("body"), flags=re.MULTILINE)
    if version_match is None:
        version_match = re.search(r"^version:\s*[\"']?([^\s\"']+)", frontmatter, flags=re.MULTILINE)
    if not version_match:
        raise SyncError("{} frontmatter has no version".format(skill_file))
    version = version_match.group(1).strip()
    if not VERSION_RE.fullmatch(version):
        raise SyncError("{} has invalid semantic version {!r}".format(skill_file, version))
    return name_match.group(1), version, frontmatter


def _frontmatter_references(frontmatter: str) -> List[str]:
    # 1.4.1 used top-level references, 1.4.2+ uses metadata.references.
    references = []
    for match in re.finditer(r"^([ \t]*)references:[ \t]*$", frontmatter, re.MULTILINE):
        for line in frontmatter[match.end():].splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            item = re.fullmatch(r"([ \t]+)-[ \t]+(.+)", line)
            if not item or len(item[1]) <= len(match[1]):
                break
            references.append(item[2].split(" #")[0].strip().strip("\"'"))
    return references


def normalize_release_root(path: Path) -> Tuple[Path, Path]:
    path = path.expanduser().resolve()
    if (path / "skill" / "SKILL.md").is_file():
        return path, path / "skill"
    if path.name == "skill" and (path / "SKILL.md").is_file():
        return path.parent, path
    raise SyncError("No SKILL.md found at release root or its skill/ directory: {}".format(path))


def resolve_bundle_root(skill_root: Path, override: Optional[Path] = None) -> Path:
    if override is not None:
        root, _ = normalize_release_root(override)
        return root
    skill_root = skill_root.expanduser().resolve()
    marker = skill_root / ".nrs_root"
    if marker.is_file():
        try:
            value = marker.read_text(encoding="utf-8-sig").strip()
        except OSError as exc:
            raise SyncError("Cannot read {}: {}".format(marker, exc)) from exc
        match = re.fullmatch(r"NRS_ROOT\s*=\s*(.+)", value)
        if not match:
            raise SyncError("{} must contain one NRS_ROOT=<absolute path> line".format(marker))
        location = Path(match[1].strip().strip("\"'"))
        if not location.is_absolute():
            raise SyncError(f"Expected an absolute NRS_ROOT in {marker}")
        return normalize_release_root(location)[0]
    return normalize_release_root(skill_root)[0]


def _validate_json_resources(root: Path) -> None:
    loaded: Dict[str, object] = {}
    for relative in KNOWLEDGE_FILES:
        path = root / relative
        if not path.is_file() or path.stat().st_size == 0:
            raise SyncError("Missing or empty required knowledge resource: {}".format(relative))
        try:
            loaded[relative] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise SyncError("Invalid JSON resource {}: {}".format(relative, exc)) from exc

    axes = loaded["knowledge/index_axes.json"]
    if not isinstance(axes, dict) or not isinstance(axes.get("axes_ranked"), list) or not isinstance(axes.get("axis_definitions"), list) or not isinstance(axes.get("raw_to_canonical"), dict):
        raise SyncError("knowledge/index_axes.json does not match the required index schema")
    methods = loaded["knowledge/index_methods.json"]
    if not isinstance(methods, dict) or not isinstance(methods.get("families_ranked"), list) or not isinstance(methods.get("method_keywords"), dict):
        raise SyncError("knowledge/index_methods.json does not match the required index schema")
    severity = loaded["knowledge/index_severity.json"]
    if not axes["axis_definitions"] or not axes["axes_ranked"] or not methods["families_ranked"]:
        raise SyncError("Empty knowledge index")
    if not all(isinstance(axis, str) for axis in axes["axis_definitions"]):
        raise SyncError("Invalid axis definitions")
    if not isinstance(severity, dict) or set(severity) != set(axes["axis_definitions"]):
        raise SyncError("knowledge/index_severity.json must match the axis definitions")
    for axis, counts in severity.items():
        if not isinstance(axis, str) or not isinstance(counts, dict):
            raise SyncError("knowledge/index_severity.json contains an invalid axis entry")
        if any(type(counts.get(key)) is not int or counts[key] < 0 for key in ("major", "minor", "minor-major")):
            raise SyncError("knowledge/index_severity.json has invalid severity counts for {}".format(axis))
    provenance = loaded["knowledge/snap_full_v1.2.json"]
    if not isinstance(provenance, dict):
        raise SyncError("knowledge/snap_full_v1.2.json must be an object")
    if not isinstance(provenance.get("label"), str) or not isinstance(provenance.get("version"), str):
        raise SyncError("knowledge/snap_full_v1.2.json is missing label/version")
    if type(provenance.get("case_count")) is not int or provenance["case_count"] < 1:
        raise SyncError("knowledge/snap_full_v1.2.json has invalid case_count")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", str(provenance.get("source_sha256", ""))):
        raise SyncError("knowledge/snap_full_v1.2.json has invalid source_sha256")


def validate_release(root: Path, interfaces: Sequence[str] = ("review", "respond", "update")) -> Release:
    root, skill_root = normalize_release_root(root)
    skill_file = skill_root / "SKILL.md"
    name, version, frontmatter = _read_skill_metadata(skill_file)
    if name != SKILL_NAME:
        raise SyncError("Expected skill name {!r}, got {!r} in {}".format(SKILL_NAME, name, skill_file))

    references = set(BASE_REFERENCES)
    references.update(_frontmatter_references(frontmatter))
    if "metadata:" in frontmatter:
        references.add("references/upstream-sync.md")
    for relative in sorted(references):
        rel_path = Path(relative)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise SyncError("Unsafe skill reference path: {}".format(relative))
        target = (skill_root / rel_path).resolve()
        try:
            target.relative_to(skill_root.resolve())
        except ValueError as exc:
            raise SyncError("Skill reference escapes its root: {}".format(relative)) from exc
        if not target.is_file() or target.stat().st_size == 0:
            raise SyncError("Missing or empty skill reference: {}".format(relative))

    requested = tuple(dict.fromkeys(interfaces or INTERFACE_FILES))
    for interface in requested:
        if interface not in INTERFACE_FILES:
            raise SyncError("Unknown interface {!r}; choose from {}".format(interface, ", ".join(INTERFACE_FILES)))
        for relative in INTERFACE_FILES[interface]:
            path = root / relative
            if not path.is_file() or path.stat().st_size == 0:
                raise SyncError("Missing or empty {} interface resource: {}".format(interface, relative))
            if path.suffix == ".py" and path.parent == root / "scripts":
                try:
                    compile(path.read_bytes(), str(path), "exec")
                except SyntaxError as exc:
                    raise SyncError(f"Invalid Python in {relative}: {exc}") from exc
    _validate_json_resources(root)
    return Release(root=root, skill_root=skill_root, version=version)


def make_manifest(root: Path, commit: Optional[str]) -> dict:
    release = validate_release(root)
    if commit is not None and not SHA_RE.fullmatch(commit):
        raise SyncError("Manifest commit must be a full 40-character Git SHA")
    files = release_file_hashes(release.root)
    return {
        "schema_version": MANIFEST_SCHEMA,
        "name": SKILL_NAME,
        "version": release.version,
        "commit": commit.lower() if commit else None,
        "files": files,
        "files_sha256": files_fingerprint(files),
    }


def verify_manifest(root: Path, manifest: dict, expected_commit: Optional[str] = None) -> Release:
    release = validate_release(root)
    if "commit" not in manifest:
        raise SyncError("Manifest is missing its commit field")
    if manifest.get("schema_version") != MANIFEST_SCHEMA or manifest.get("name") != SKILL_NAME:
        raise SyncError("Release manifest has an unsupported schema or skill name")
    if manifest.get("version") != release.version:
        raise SyncError("Release manifest version does not match SKILL.md")
    commit = manifest.get("commit")
    if commit is not None and (not isinstance(commit, str) or not SHA_RE.fullmatch(commit)):
        raise SyncError("Release manifest contains an invalid commit SHA")
    if expected_commit is not None and str(commit).lower() != expected_commit.lower():
        raise SyncError("Release manifest commit does not match .upstream-commit")
    expected_files = manifest.get("files")
    if not isinstance(expected_files, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in expected_files.items()):
        raise SyncError("Release manifest has no valid file hash map")
    if manifest.get("files_sha256") != files_fingerprint(expected_files):
        raise SyncError("Release manifest file-map digest is invalid")
    actual_files = release_file_hashes(release.root)
    if actual_files != expected_files:
        missing = sorted(set(expected_files) - set(actual_files))
        added = sorted(set(actual_files) - set(expected_files))
        changed = sorted(k for k in set(actual_files) & set(expected_files) if actual_files[k] != expected_files[k])
        raise SyncError("Release integrity check failed (missing={}, added={}, changed={})".format(missing[:5], added[:5], changed[:5]))
    release.manifest = manifest
    return release


def _load_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SyncError("Cannot read JSON state {}: {}".format(path, exc)) from exc
    if not isinstance(value, dict):
        raise SyncError("JSON state must be an object: {}".format(path))
    return value


def _write_json_atomic(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".{}.".format(path.name), suffix=".tmp", dir=str(path.parent))
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(str(temp_path), str(path))
        try:
            dir_fd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    finally:
        if temp_path.exists():
            temp_path.unlink()


def _write_manifest(path: Path, manifest: dict) -> None:
    _write_json_atomic(path, manifest)


def _marker_commit(skill_root: Path) -> Optional[str]:
    marker = skill_root / COMMIT_MARKER_NAME
    if not marker.is_file():
        return None
    value = marker.read_text(encoding="ascii").strip()
    if not SHA_RE.fullmatch(value):
        raise SyncError(f"Invalid commit in {marker}")
    return value.lower()


def read_release_manifest(root: Path) -> Optional[dict]:
    path = root / RELEASE_MANIFEST_NAME
    if not path.is_file():
        return None
    return _load_json(path)


def _local_release(path: Path) -> Release:
    root, skill = normalize_release_root(path)
    manifest = read_release_manifest(root)
    if manifest is not None:
        return verify_manifest(root, manifest, _marker_commit(skill))
    release = validate_release(root)
    if (root / "scripts/sync_upstream.py").is_file():
        raise SyncError(f"Missing {RELEASE_MANIFEST_NAME} in {root}")
    # Legacy releases have no published checksums. Git verifies the initial
    # checkout, and the cache records the hashes for subsequent use.
    release.manifest = make_manifest(root, None)
    return release


def _selection(release: Release, source: str, status: str) -> dict:
    return {
        "schema_version": CURRENT_SCHEMA,
        "skill": SKILL_NAME,
        "version": release.version,
        "source": source,
        "commit": release.manifest["commit"],
        "release_root": str(release.root),
        "files_sha256": release.manifest["files_sha256"],
        "selected_at": datetime.now(timezone.utc).isoformat(),
        "sync_status": status,
    }


def _verify_snapshot(snapshot_dir: Path, expected_commit: str) -> Release:
    root = snapshot_dir / "root"
    if snapshot_dir.is_symlink() or root.is_symlink() or snapshot_dir.parent.is_symlink():
        raise SyncError(f"Invalid snapshot path: {root}")
    manifest = _load_json(snapshot_dir / CACHE_MANIFEST_NAME)
    if manifest.get("commit") != expected_commit:
        raise SyncError("Snapshot SHA differs from cache key")
    release = verify_manifest(root, manifest, expected_commit)
    published = read_release_manifest(root)
    if published is not None:
        if dict(published, commit=expected_commit) != manifest or published.get("commit") not in (None, expected_commit):
            raise SyncError("Cached release manifest differs from snapshot")
    elif (root / "scripts/sync_upstream.py").exists():
        raise SyncError("Missing cached release manifest")
    return release


def _active(cache: Path, bundle: Optional[Release]) -> Optional[dict]:
    try:
        state = _load_json(cache / "current.json")
        for item in (state, state.get("previous")):
            if not isinstance(item, dict):
                continue
            commit = item.get("commit")
            if not isinstance(commit, str) or not SHA_RE.fullmatch(commit):
                continue
            if item.get("source") == "snapshot":
                release = _cached_snapshot(cache, commit)
            elif item.get("source") == "bundled":
                release = bundle
            else:
                continue
            if release:
                selected = _selection(release, item["source"], "offline")
                if all(item.get(k) == selected[k] for k in (
                    "schema_version", "skill", "commit", "version", "files_sha256", "release_root"
                )):
                    return selected
    except ERRORS:
        pass
    return None


@contextmanager
def _cache_lock(cache: Path):
    """Serialize publication and pointer changes. OS locks expire on process exit."""
    cache.mkdir(parents=True, exist_ok=True)
    with (cache / ".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _run_git(args: Sequence[str], timeout: float, cwd: Optional[Path] = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git"] + list(args), cwd=str(cwd) if cwd else None,
            capture_output=True, text=True, timeout=timeout, check=False,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except FileNotFoundError as exc:
        raise SyncError("Git is required for upstream version selection") from exc
    except subprocess.TimeoutExpired as exc:
        raise SyncError("Git operation timed out after {} seconds".format(timeout)) from exc


def _git_output(args: Sequence[str], timeout: float, cwd: Optional[Path] = None) -> str:
    result = _run_git(args, timeout, cwd)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise SyncError("git {} failed: {}".format(" ".join(args), detail))
    return result.stdout.strip()


def resolve_main(repo_url: str, timeout: float = 2.0) -> Target:
    output = _git_output(["ls-remote", "--heads", repo_url, "refs/heads/main"], timeout)
    rows = [line.split() for line in output.splitlines() if line.strip()]
    matches = [row for row in rows if len(row) >= 2 and row[1] == "refs/heads/main"]
    if len(matches) != 1 or not SHA_RE.fullmatch(matches[0][0]):
        raise SyncError("Upstream did not return one valid refs/heads/main commit")
    return Target(commit=matches[0][0].lower(), ref="refs/heads/main")


def resolve_version(repo_url: str, version: str, timeout: float = 2.0) -> Target:
    refs = ["refs/tags/v{}".format(version), "refs/tags/{}".format(version)]
    patterns: List[str] = []
    for ref in refs:
        patterns.extend((ref, ref + "^{}"))
    output = _git_output(["ls-remote", "--tags", repo_url] + patterns, timeout)
    values: Dict[str, str] = {}
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            values[parts[1]] = parts[0].lower()
    commits = set()
    chosen_ref = None
    for ref in refs:
        candidate = values.get(ref + "^{}") or values.get(ref)
        if candidate and SHA_RE.fullmatch(candidate):
            commits.add(candidate)
            chosen_ref = ref
    if not commits:
        raise SyncError("No exact upstream tag found for version {} (tried {})".format(version, ", ".join(refs)))
    if len(commits) != 1:
        raise SyncError("Version {} resolves to multiple upstream commits; pin a full SHA".format(version))
    commit = next(iter(commits))
    if chosen_ref is None:
        raise SyncError("Could not resolve version tag {}".format(version))
    return Target(commit=commit, ref=chosen_ref, version=version)


def resolve_commit(commit: str) -> Target:
    if not SHA_RE.fullmatch(commit):
        raise SyncError("Commit pin must be a full 40-character Git SHA")
    return Target(commit=commit.lower(), ref=commit.lower())


def _offline_version(cache: Path, bundle: Optional[Release], version: str) -> dict:
    matches = {}
    if bundle and bundle.version == version:
        matches[bundle.manifest["files_sha256"]] = _selection(bundle, "bundled", "offline")
    snapshots = cache / "snapshots"
    if snapshots.is_dir():
        for path in snapshots.iterdir():
            if not SHA_RE.fullmatch(path.name):
                continue
            release = _cached_snapshot(cache, path.name)
            if release and release.version == version:
                key = release.manifest["files_sha256"]
                if key in matches and matches[key]["commit"] not in (None, path.name):
                    raise SyncError(f"Version {version} matches multiple commits, use --commit")
                matches[key] = _selection(release, "snapshot", "offline")
    if len(matches) > 1:
        raise SyncError(f"Ambiguous version {version}, use --commit or --snapshot")
    if not matches:
        raise SyncError(f"Version {version} unavailable offline")
    return next(iter(matches.values()))


def _cached_snapshot(cache_root: Path, commit: str) -> Optional[Release]:
    snapshot_dir = cache_root / "snapshots" / commit.lower()
    if not snapshot_dir.is_dir():
        return None
    try:
        return _verify_snapshot(snapshot_dir, commit)
    except ERRORS:
        return None


def _quarantine_snapshot(cache_root: Path, snapshot_dir: Path) -> None:
    if not snapshot_dir.exists():
        return
    quarantine = cache_root / "corrupt"
    quarantine.mkdir(parents=True, exist_ok=True)
    destination = quarantine / "{}-{}".format(snapshot_dir.name, uuid4().hex)
    os.replace(str(snapshot_dir), str(destination))


def _download_snapshot(cache_root: Path, repo_url: str, target: Target, download_timeout: float) -> Release:
    snapshots = cache_root / "snapshots"
    snapshots.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=str(cache_root)))
    checkout = staging / "checkout"
    try:
        checkout.mkdir()
        _git_output(["init", "--quiet"], download_timeout, checkout)
        _git_output(["config", "core.autocrlf", "false"], download_timeout, checkout)
        _git_output(["remote", "add", "origin", repo_url], download_timeout, checkout)
        fetch = _run_git(["fetch", "--quiet", "--depth=1", "--no-tags", "origin", target.ref], download_timeout, checkout)
        if fetch.returncode != 0:
            detail = (fetch.stderr or fetch.stdout).strip()
            raise SyncError("Could not fetch pinned upstream ref {}: {}".format(target.ref, detail))
        checkout_sha = _git_output(["rev-parse", "FETCH_HEAD^{commit}"], download_timeout, checkout).lower()
        # For a lightweight branch or tag, FETCH_HEAD must resolve to the requested immutable commit.
        if checkout_sha != target.commit.lower():
            raise SyncError("Fetched ref resolved to {}, expected {}".format(checkout_sha, target.commit))
        _git_output(["checkout", "--quiet", "--detach", checkout_sha], download_timeout, checkout)
        head = _git_output(["rev-parse", "HEAD"], download_timeout, checkout).lower()
        if head != target.commit.lower():
            raise SyncError("Checked out {}, expected {}".format(head, target.commit))
        fsck = _run_git(["fsck", "--full", "--no-reflogs"], download_timeout, checkout)
        if fsck.returncode != 0:
            raise SyncError("Git object integrity check failed: {}".format((fsck.stderr or fsck.stdout).strip()))

        # Git checkout prevents archive path traversal; reject symlink resources before caching.
        for path in checkout.rglob("*"):
            if path.is_symlink():
                raise SyncError("Upstream snapshot contains a symlink: {}".format(path.relative_to(checkout)))
        shutil.rmtree(checkout / ".git")
        release = _local_release(checkout)
        if target.version and release.version != target.version:
            raise SyncError("Pinned tag {} contains skill version {}, not {}".format(target.ref, release.version, target.version))
        if release.manifest.get("commit") not in (None, target.commit):
            raise SyncError("Published commit and Git checkout differ")
        manifest = dict(release.manifest, commit=target.commit)
        snapshot_stage = staging / "snapshot"
        snapshot_stage.mkdir()
        final_root = snapshot_stage / "root"
        os.replace(str(checkout), str(final_root))
        _write_manifest(snapshot_stage / CACHE_MANIFEST_NAME, manifest)

        final_dir = snapshots / target.commit.lower()
        _verify_snapshot(snapshot_stage, target.commit)
        if final_dir.exists():
            _quarantine_snapshot(cache_root, final_dir)
        os.replace(str(snapshot_stage), str(final_dir))
        release = _verify_snapshot(final_dir, target.commit)
        return release
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _choose_target(args, cache: Path, bundle: Optional[Release], target: Target) -> dict:
    if bundle and target.commit == bundle.manifest.get("commit"):
        release, source, status = bundle, "bundled", "bundled"
    else:
        source = "snapshot"
        release = _cached_snapshot(cache, target.commit)
        status = "cache_hit"
        if not release:
            if args.offline:
                raise SyncError(f"Commit {target.commit} unavailable offline")
            release = _download_snapshot(cache, args.repo_url, target, args.download_timeout)
            status = "snapshot"
    if target.version and target.version != release.version:
        raise SyncError(f"Tag {target.ref} contains version {release.version}")
    return _selection(release, source, status)


def _fallback(cache: Path, bundle: Optional[Release], reason: Optional[str] = None) -> dict:
    selected = _active(cache, bundle)
    if not selected and bundle:
        selected = _selection(bundle, "bundled", "offline")
    if not selected:
        raise SyncError(f"No verified local release available. {reason or ''}")
    if reason:
        selected.update(sync_status="fallback", fallback_reason=reason)
    return selected


def sync(args: argparse.Namespace) -> dict:
    if args.snapshot is not None:
        root, _ = normalize_release_root(args.snapshot)
        if root.name == "root" and SHA_RE.fullmatch(root.parent.name):
            return _selection(_verify_snapshot(root.parent, root.parent.name), "snapshot", "local")
        return _selection(_local_release(root), "local", "local")

    version = args.version
    if version is not None:
        version = version.removeprefix("v")
        if not VERSION_RE.fullmatch(version):
            raise SyncError("Expected a version such as 1.4.2 or v1.4.2")
    pin = resolve_commit(args.commit) if args.commit is not None else None
    cache = (args.cache_dir or Path(tempfile.gettempdir()) / CACHE_NAME).expanduser().resolve()
    try:
        root = resolve_bundle_root(args.skill_root or _default_skill_root(), args.release_root)
        bundle = _local_release(root)
        bundle_error = None
    except ERRORS as exc:
        bundle = None
        bundle_error = str(exc)

    if args.offline:
        if version:
            return _offline_version(cache, bundle, version)
        if pin:
            return _choose_target(args, cache, bundle, pin)
        return _fallback(cache, bundle, bundle_error)

    try:
        with _cache_lock(cache):
            if version:
                target = resolve_version(args.repo_url, version, args.lookup_timeout)
            else:
                target = pin or resolve_main(args.repo_url, args.lookup_timeout)
            selected = _choose_target(args, cache, bundle, target)
            # Explicit choices belong to this task only.
            if version or pin:
                return selected
            active = _active(cache, bundle)
            state = selected.copy()
            if active and active["commit"] != target.commit:
                state["previous"] = active
            elif active and active["release_root"] == selected["release_root"]:
                current = _load_json(cache / "current.json")
                if current.get("commit") == target.commit:
                    return selected
            _write_json_atomic(cache / "current.json", state)
            return selected
    except ERRORS as exc:
        if version or pin:
            raise
        reason = str(exc)
        if bundle_error:
            reason += f". Bundled release unavailable: {bundle_error}"
        return _fallback(cache, bundle, reason)


def _default_skill_root() -> Path:
    script_root = Path(__file__).resolve().parents[1]
    if (script_root / "skill" / "SKILL.md").is_file():
        return script_root / "skill"
    if (script_root / "SKILL.md").is_file():
        return script_root
    raise SyncError("Could not infer installed skill root; pass --skill-root")


def _emit(record: dict, json_output: bool) -> None:
    if json_output:
        print(json.dumps(record, ensure_ascii=False, sort_keys=True))
        return
    print("{skill} v{version}: {source} ({status})".format(
        skill=record.get("skill", SKILL_NAME), version=record.get("version", "unknown"),
        source=record.get("source", "unknown"), status=record.get("sync_status", "selected")))
    print("release_root={}".format(record.get("release_root", "")))
    if record.get("commit"):
        print("commit={}".format(record["commit"]))
    if record.get("fallback_reason"):
        print("fallback_reason={}".format(record["fallback_reason"]))


def _handle_sync(args: argparse.Namespace) -> int:
    try:
        record = sync(args)
    except ERRORS as exc:
        print("sync failed: {}".format(exc), file=sys.stderr)
        return 2
    record.setdefault("skill", SKILL_NAME)
    _emit(record, args.json)
    return 0


def _handle_manifest(args: argparse.Namespace, verify: bool) -> int:
    try:
        root, _ = normalize_release_root(args.release_root)
        if verify:
            manifest = read_release_manifest(root)
            if manifest is None:
                raise SyncError("{} is missing {}".format(root, RELEASE_MANIFEST_NAME))
            marker = _marker_commit(root / "skill") if (root / "skill" / "SKILL.md").is_file() else _marker_commit(root)
            release = verify_manifest(root, manifest, marker)
            result = {"skill": SKILL_NAME, "version": release.version, "commit": manifest.get("commit"),
                      "files_sha256": manifest["files_sha256"], "release_root": str(root)}
        else:
            manifest = make_manifest(root, args.commit)
            _write_manifest(root / RELEASE_MANIFEST_NAME, manifest)
            result = {"skill": SKILL_NAME, "version": manifest["version"], "commit": manifest["commit"],
                      "files_sha256": manifest["files_sha256"], "release_root": str(root)}
        if args.json:
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        else:
            print("PASS: {} v{} manifest {}".format(SKILL_NAME, result["version"], "verified" if verify else "written"))
        return 0
    except ERRORS as exc:
        print("manifest {} failed: {}".format("verification" if verify else "creation", exc), file=sys.stderr)
        return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    sync_parser = commands.add_parser("sync", help="select and activate one complete release")
    sync_parser.add_argument("--skill-root", type=Path, help="installed skill directory containing SKILL.md")
    sync_parser.add_argument("--release-root", type=Path, help="override bundled release root")
    sync_parser.add_argument("--cache-dir", type=Path, help="override the user temporary cache")
    sync_parser.add_argument("--repo-url", default=REPOSITORY_URL, help=argparse.SUPPRESS)
    pins = sync_parser.add_mutually_exclusive_group()
    pins.add_argument("--version", help="pin an exact upstream version tag, with or without leading v")
    pins.add_argument("--commit", help="pin an exact 40-character upstream commit SHA")
    pins.add_argument("--snapshot", type=Path, help="pin a local complete release snapshot")
    sync_parser.add_argument("--offline", action="store_true", help="do not query or fetch upstream")
    sync_parser.add_argument("--lookup-timeout", type=float, default=2.0, help="timeout for the lightweight ref lookup")
    sync_parser.add_argument("--download-timeout", type=float, default=120.0, help="timeout for Git fetch and object verification")
    sync_parser.add_argument("--json", action="store_true", help="emit machine-readable selection result")
    sync_parser.set_defaults(handler=_handle_sync)

    for command_name, verify in (("create-manifest", False), ("verify-bundle", True)):
        manifest_parser = commands.add_parser(command_name, help="create or verify the bundled resource manifest")
        manifest_parser.add_argument("--release-root", type=Path, default=Path(__file__).resolve().parents[1])
        if not verify:
            manifest_parser.add_argument("--commit", help="verified full source commit SHA to record")
        manifest_parser.add_argument("--json", action="store_true")
        manifest_parser.set_defaults(handler=lambda args, checked=verify: _handle_manifest(args, checked))
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
