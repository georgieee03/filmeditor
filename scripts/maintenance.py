#!/usr/bin/env python3
"""Conservative, reviewable cleanup for FilmEditor caches and source bytecode.

This module intentionally has no FilmEditor imports. A plan records exact file
fingerprints; apply revalidates the plan and current workspace policy before it
removes any file. Media cache removal is gated on the native workspace lock,
process/open-file probes, and a live scan of project references.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time
from urllib.parse import unquote
import uuid
import xml.etree.ElementTree as ET


POLICY = "filmeditor-maintenance-v1"
DEFAULT_TTL_DAYS = 7
MAX_TTL_DAYS = 365
DEFAULT_MAX_BYTES = 1024**3
MAX_ALLOWED_BYTES = 1024**3
MAX_PLAN_AGE_NS = 24 * 60 * 60 * 1_000_000_000
MAX_PLAN_FILE_BYTES = 4 * 1024 * 1024
MAX_APPLY_REPORT_BYTES = 16 * 1024 * 1024
MAX_REFERENCE_FILE_BYTES = 32 * 1024 * 1024
MAX_REFERENCE_SCAN_BYTES = 256 * 1024 * 1024
MAX_CANDIDATES = 10_000
MAX_REFERENCE_FILES = 20_000
REFERENCE_TEXT_SUFFIXES = {
    ".json", ".jsonl", ".ndjson", ".mlt", ".xml", ".svg", ".html", ".htm",
    ".js", ".mjs", ".cjs", ".css", ".txt", ".md", ".log", ".yaml",
    ".yml", ".toml", ".csv", ".tsv", ".srt", ".vtt", ".py", ".sh",
}

OWNED_SOURCE_DIRS = ("film", "scripts", "tests")
SOURCE_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,180}\.pyc$")
SOURCE_DIR_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,119}$")
PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
HEX16 = r"[0-9a-f]{16}"
CACHE_NAME_RE = re.compile(
    rf"^(?:thumb-{HEX16}\.jpg|wave-{HEX16}\.png|"
    rf"frame-[0-9a-f]{{12}}-[0-9]{{1,12}}\.png|"
    rf"proxy-{HEX16}\.mp4|source-{HEX16}\.jpg)$"
)
BLOCKED_SOURCE_PARTS = {
    ".venv", ".deps", "node_modules", ".git", "reports", "cache", "originals",
    "references", "exports", "generated", "workspace", "user-data", "uploads",
}
PROCESS_BASENAMES = {
    "filmeditor", "shotcut", "ffmpeg", "ffprobe", "melt", "hyperframes"
}
SHELL_BASENAMES = {"sh", "bash", "zsh", "fish", "dash", "ksh"}
PYTHON_BASENAMES = {"python", "python2", "python3", "python3.10", "python3.11", "python3.12", "python3.13"}


class MaintenanceError(Exception):
    """A fail-closed maintenance condition suitable for a CLI diagnostic."""


def _default_repo() -> Path:
    return Path(__file__).resolve().parent.parent


def _absolute(path: os.PathLike[str] | str) -> Path:
    return Path(os.path.abspath(os.fspath(Path(path).expanduser())))


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _reject_constant(value: str) -> None:
    raise ValueError(f"invalid JSON numeric constant: {value}")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _load_json_bytes(raw: bytes) -> object:
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant)


def _json_bytes(value: object) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _safe_relative(relative: str) -> PurePosixPath:
    if not isinstance(relative, str) or not relative or "\\" in relative:
        raise MaintenanceError("plan contains an invalid relative path")
    path = PurePosixPath(relative)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise MaintenanceError("plan contains an unsafe relative path")
    if path.as_posix() != relative:
        raise MaintenanceError("plan path is not canonical")
    return path


def _source_path_allowed(relative: str) -> bool:
    try:
        parts = _safe_relative(relative).parts
    except MaintenanceError:
        return False
    if len(parts) < 3 or parts[0] not in OWNED_SOURCE_DIRS:
        return False
    try:
        cache_index = parts.index("__pycache__")
    except ValueError:
        return False
    if cache_index != len(parts) - 2 or not SOURCE_NAME_RE.fullmatch(parts[-1]):
        return False
    for part in parts[:cache_index]:
        if part.startswith(".") or part in BLOCKED_SOURCE_PARTS or not SOURCE_DIR_RE.fullmatch(part):
            return False
    return True


def _open_directory(root: Path, relative_parts: tuple[str, ...] = ()) -> int:
    """Open a directory chain relative to root without following symlinks."""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(root, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise MaintenanceError(f"not a directory: {root}")
        for part in relative_parts:
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
            st = os.fstat(fd)
            if not stat.S_ISDIR(st.st_mode):
                raise MaintenanceError(f"not a directory: {part}")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _lstat_relative(root: Path, relative: str) -> os.stat_result:
    parts = _safe_relative(relative).parts
    if not parts:
        raise MaintenanceError("empty relative path")
    parent_fd = _open_directory(root, tuple(parts[:-1]))
    try:
        return os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
    finally:
        os.close(parent_fd)


def _stat_fingerprint(st: os.stat_result) -> dict[str, int]:
    return {
        "dev": int(st.st_dev),
        "ino": int(st.st_ino),
        "size": int(st.st_size),
        "mtime_ns": int(st.st_mtime_ns),
        "ctime_ns": int(st.st_ctime_ns),
    }


def _same_stat(left: os.stat_result, right: os.stat_result) -> bool:
    return _stat_fingerprint(left) == _stat_fingerprint(right) and left.st_nlink == right.st_nlink


def _fingerprint_at(root: Path, relative: str) -> dict[str, object]:
    """Hash a single regular, unlinked file through no-follow directory fds."""
    parts = _safe_relative(relative).parts
    if not parts:
        raise MaintenanceError("empty relative path")
    parent_fd = _open_directory(root, tuple(parts[:-1]))
    file_fd = -1
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        file_fd = os.open(parts[-1], flags, dir_fd=parent_fd)
        before = os.fstat(file_fd)
        path_before = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise MaintenanceError("candidate is not a single-link regular file")
        if not _same_stat(before, path_before):
            raise MaintenanceError("candidate changed while it was opened")
        digest = hashlib.sha256()
        while True:
            block = os.read(file_fd, 1024 * 1024)
            if not block:
                break
            digest.update(block)
        after = os.fstat(file_fd)
        path_after = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
        if not _same_stat(before, after) or not _same_stat(after, path_after):
            raise MaintenanceError("candidate changed while it was hashed")
        result: dict[str, object] = _stat_fingerprint(after)
        result["sha256"] = digest.hexdigest()
        return result
    finally:
        if file_fd >= 0:
            os.close(file_fd)
        os.close(parent_fd)


def _safe_scandir(path: Path) -> list[os.DirEntry[str]]:
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode):
        raise MaintenanceError(f"not a real directory: {path}")
    with os.scandir(path) as entries:
        return list(entries)


def _path_is_directory(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    return stat.S_ISDIR(st.st_mode)


def _tracked_paths(repo: Path) -> set[str]:
    command = ["git", "-C", str(repo), "ls-files", "-z", "--cached"]
    completed = subprocess.run(command, capture_output=True, check=False)
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", "replace").strip()[:300]
        raise MaintenanceError("git could not verify tracked source files" + (f": {detail}" if detail else ""))
    try:
        return {name.decode("utf-8") for name in completed.stdout.split(b"\0") if name}
    except UnicodeDecodeError as exc:
        raise MaintenanceError("git returned a non-UTF-8 tracked path") from exc


def _walk_owned_source(repo: Path, cutoff_ns: int, issues: list[str]) -> list[dict[str, object]]:
    try:
        tracked = _tracked_paths(repo)
    except (OSError, MaintenanceError) as exc:
        issues.append(f"source bytecode scan blocked: {exc}")
        return []

    pending: list[dict[str, object]] = []
    for top in OWNED_SOURCE_DIRS:
        base = repo / top
        try:
            base_st = os.lstat(base)
            if not stat.S_ISDIR(base_st.st_mode):
                issues.append(f"source tree skipped because it is not a real directory: {top}")
                continue
        except FileNotFoundError:
            continue
        except OSError as exc:
            issues.append(f"source tree scan failed for {top}: {exc}")
            continue

        stack = [base]
        while stack:
            directory = stack.pop()
            try:
                entries = _safe_scandir(directory)
            except OSError as exc:
                issues.append(f"source directory scan failed: {directory.relative_to(repo).as_posix()}: {exc}")
                continue
            for entry in entries:
                path = Path(entry.path)
                relative = path.relative_to(repo).as_posix()
                parts = PurePosixPath(relative).parts
                if any(part.startswith(".") or part in BLOCKED_SOURCE_PARTS for part in parts):
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    issues.append(f"source entry stat failed: {relative}: {exc}")
                    continue
                if stat.S_ISLNK(st.st_mode):
                    continue
                if stat.S_ISDIR(st.st_mode):
                    if entry.name == "__pycache__":
                        for cached in _safe_source_cache_entries(repo, path, tracked, cutoff_ns, issues):
                            pending.append(cached)
                    else:
                        stack.append(path)
    return pending


def _safe_source_cache_entries(
    repo: Path, cache_dir: Path, tracked: set[str], cutoff_ns: int, issues: list[str]
) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    try:
        entries = _safe_scandir(cache_dir)
    except OSError as exc:
        issues.append(f"bytecode directory scan failed: {cache_dir.relative_to(repo).as_posix()}: {exc}")
        return result
    for entry in entries:
        if not SOURCE_NAME_RE.fullmatch(entry.name):
            continue
        relative = Path(entry.path).relative_to(repo).as_posix()
        if relative in tracked:
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError as exc:
            issues.append(f"bytecode candidate stat failed: {relative}: {exc}")
            continue
        if stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_mtime_ns <= cutoff_ns:
            result.append({"kind": "source_bytecode", "path": relative, **_stat_fingerprint(st)})
    return result


def _project_roots(library: Path, issues: list[str]) -> list[tuple[str, Path]]:
    roots = [("legacy", library)]
    projects = library / "projects"
    try:
        project_st = os.lstat(projects)
    except FileNotFoundError:
        return roots
    except OSError as exc:
        issues.append(f"project directory scan failed: {exc}")
        return roots
    if not stat.S_ISDIR(project_st.st_mode):
        issues.append("project directory scan blocked: projects is not a real directory")
        return roots
    try:
        entries = _safe_scandir(projects)
    except OSError as exc:
        issues.append(f"project directory scan failed: {exc}")
        return roots
    for entry in entries:
        if not PROJECT_ID_RE.fullmatch(entry.name):
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError as exc:
            issues.append(f"project entry stat failed: {entry.name}: {exc}")
            continue
        if stat.S_ISDIR(st.st_mode):
            roots.append((entry.name, Path(entry.path)))
        elif stat.S_ISLNK(st.st_mode):
            issues.append(f"project directory is a symlink and will be ignored: {entry.name}")
    return roots


def _protected_config_path(repo: Path, configured: str | None) -> Path:
    if configured:
        candidate = Path(configured).expanduser()
        return _absolute(candidate if candidate.is_absolute() else repo / candidate)
    return repo / "reports" / "maintenance" / "protected-projects.json"


def _read_protected_ids(path: Path) -> set[str]:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return set()
    if not stat.S_ISREG(st.st_mode) or st.st_size > 1024 * 1024:
        raise MaintenanceError("protected-projects file must be a regular JSON file under 1 MiB")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or opened.st_size > 1024 * 1024 or not _same_stat(st, os.stat(path, follow_symlinks=False)):
            raise MaintenanceError("protected-projects file changed while it was opened")
        raw = b""
        while len(raw) <= 1024 * 1024:
            block = os.read(fd, 64 * 1024)
            if not block:
                break
            raw += block
        if len(raw) > 1024 * 1024:
            raise MaintenanceError("protected-projects file exceeds 1 MiB")
    finally:
        os.close(fd)
    try:
        value = _load_json_bytes(raw)
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise MaintenanceError(f"protected-projects file is malformed: {exc}") from exc
    if isinstance(value, list):
        projects = value
    elif isinstance(value, dict) and set(value) == {"protected_projects"}:
        projects = value["protected_projects"]
    else:
        raise MaintenanceError("protected-projects JSON must be an array or an object with only protected_projects")
    if not isinstance(projects, list) or len(projects) > 10_000:
        raise MaintenanceError("protected-projects must be a bounded array")
    result: set[str] = set()
    for ident in projects:
        if not isinstance(ident, str) or not (ident == "legacy" or PROJECT_ID_RE.fullmatch(ident)):
            raise MaintenanceError("protected-projects contains an invalid project id")
        result.add(ident)
    return result


def _protected_markers(roots: list[tuple[str, Path]], issues: list[str]) -> set[str]:
    result: set[str] = set()
    for ident, root in roots:
        marker = root / "RETAINED_EDIT.md"
        try:
            os.lstat(marker)
        except FileNotFoundError:
            continue
        except OSError as exc:
            issues.append(f"retained marker check failed for {ident}: {exc}")
            result.add(ident)
        else:
            result.add(ident)
    return result


def _cache_relative(project_id: str, filename: str) -> str:
    if project_id == "legacy":
        return f"cache/{filename}"
    return f"projects/{project_id}/cache/{filename}"


def _media_project_id(relative: str) -> str:
    parts = _safe_relative(relative).parts
    if len(parts) == 2 and parts[0] == "cache":
        return "legacy"
    if len(parts) == 4 and parts[0] == "projects" and parts[2] == "cache":
        return parts[1]
    raise MaintenanceError("media candidate is outside the cache allowlist")


def _enumerate_media(
    library: Path,
    cutoff_ns: int,
    protected: set[str],
    issues: list[str],
    retained_ids: set[str] | None = None,
) -> list[dict[str, object]]:
    pending: list[dict[str, object]] = []
    roots = _project_roots(library, issues)
    marked = _protected_markers(roots, issues)
    if retained_ids is not None:
        retained_ids.update(marked)
    protected_all = protected | marked
    for ident, workspace in roots:
        if ident in protected_all:
            continue
        cache = workspace / "cache"
        try:
            cache_st = os.lstat(cache)
        except FileNotFoundError:
            continue
        except OSError as exc:
            issues.append(f"cache directory check failed for {ident}: {exc}")
            continue
        if not stat.S_ISDIR(cache_st.st_mode):
            issues.append(f"cache directory is not a real directory for {ident}")
            continue
        try:
            entries = _safe_scandir(cache)
        except OSError as exc:
            issues.append(f"cache directory scan failed for {ident}: {exc}")
            continue
        for entry in entries:
            if not CACHE_NAME_RE.fullmatch(entry.name):
                continue
            relative = _cache_relative(ident, entry.name)
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as exc:
                issues.append(f"media candidate stat failed for {relative}: {exc}")
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                continue
            if st.st_mtime_ns > cutoff_ns:
                continue
            pending.append({"kind": "media_cache", "path": relative, **_stat_fingerprint(st)})
    return pending


def _select_and_fingerprint(
    pending: list[dict[str, object]], root_for_kind: dict[str, Path], max_bytes: int, issues: list[str]
) -> list[dict[str, object]]:
    pending.sort(key=lambda item: (int(item["mtime_ns"]), str(item["path"]), str(item["kind"])))
    selected: list[dict[str, object]] = []
    used = 0
    for item in pending:
        size = int(item["size"])
        if len(selected) >= MAX_CANDIDATES:
            issues.append(f"candidate cap reached; skipped {len(pending) - len(selected)} additional candidates")
            break
        if size > max_bytes - used:
            issues.append(f"byte budget excluded candidate: {item['path']} ({size} bytes)")
            continue
        selected.append(item)
        used += size
    result: list[dict[str, object]] = []
    for item in selected:
        kind = str(item["kind"])
        relative = str(item["path"])
        try:
            fingerprint = _fingerprint_at(root_for_kind[kind], relative)
            for key in ("dev", "ino", "size", "mtime_ns", "ctime_ns"):
                if fingerprint[key] != item[key]:
                    raise MaintenanceError("candidate changed before its plan fingerprint was recorded")
            result.append({"kind": kind, "path": relative, **fingerprint})
        except (OSError, MaintenanceError) as exc:
            issues.append(f"candidate fingerprint failed for {relative}: {exc}")
    return result


def audit(
    repo: Path,
    library: Path,
    *,
    ttl_days: int = DEFAULT_TTL_DAYS,
    max_bytes: int = DEFAULT_MAX_BYTES,
    extra_protected: set[str] | None = None,
    protected_file: Path | None = None,
    now_ns: int | None = None,
) -> dict[str, object]:
    if not DEFAULT_TTL_DAYS <= ttl_days <= MAX_TTL_DAYS:
        raise MaintenanceError(f"ttl-days must be between {DEFAULT_TTL_DAYS} and {MAX_TTL_DAYS}")
    if not 1 <= max_bytes <= MAX_ALLOWED_BYTES:
        raise MaintenanceError(f"max-bytes must be between 1 and {MAX_ALLOWED_BYTES}")
    repo = _absolute(repo)
    library = _absolute(library)
    now_ns = time.time_ns() if now_ns is None else now_ns
    cutoff_ns = now_ns - ttl_days * 24 * 60 * 60 * 1_000_000_000
    issues: list[str] = []
    sources = _walk_owned_source(repo, cutoff_ns, issues)
    protected_ids = set(extra_protected or ())
    protection_failed = False
    if protected_file is not None:
        try:
            protected_ids.update(_read_protected_ids(protected_file))
        except (OSError, MaintenanceError) as exc:
            issues.append(f"media cleanup blocked by protected-projects configuration: {exc}")
            protection_failed = True
    media: list[dict[str, object]] = []
    if protection_failed:
        issues.append("media candidates excluded because protection policy could not be verified")
    else:
        before = len(issues)
        marker_ids: set[str] = set()
        media = _enumerate_media(library, cutoff_ns, protected_ids, issues, marker_ids)
        protected_ids.update(marker_ids)
        if any("cache directory" in issue or "project directory" in issue or "project entry" in issue for issue in issues[before:]):
            # A partial media walk cannot establish a complete conservative plan.
            media = []
            issues.append("media candidates excluded because the cache tree could not be fully scanned")
    candidates = _select_and_fingerprint(
        sources + media,
        {"source_bytecode": repo, "media_cache": library},
        max_bytes,
        issues,
    )
    return {
        "policy": POLICY,
        "scanned_at_ns": now_ns,
        "repo_root": str(repo),
        "library_root": str(library),
        "ttl_days": ttl_days,
        "max_bytes": max_bytes,
        "protected_projects": sorted(protected_ids),
        "source_candidates": [item for item in candidates if item["kind"] == "source_bytecode"],
        "media_candidates": [item for item in candidates if item["kind"] == "media_cache"],
        "candidate_bytes": sum(int(item["size"]) for item in candidates),
        "issues": issues,
    }


def _plan_digest(plan_without_digest: dict[str, object]) -> str:
    return hashlib.sha256(_canonical_json(plan_without_digest)).hexdigest()


def build_plan(audit_result: dict[str, object], *, created_ns: int | None = None) -> dict[str, object]:
    created_ns = int(audit_result["scanned_at_ns"]) if created_ns is None else created_ns
    body: dict[str, object] = {
        "version": 1,
        "policy": POLICY,
        "created_at_ns": created_ns,
        "expires_at_ns": created_ns + MAX_PLAN_AGE_NS,
        "repo_root": str(audit_result["repo_root"]),
        "library_root": str(audit_result["library_root"]),
        "ttl_days": int(audit_result["ttl_days"]),
        "max_bytes": int(audit_result["max_bytes"]),
        "protected_projects": list(audit_result["protected_projects"]),
        "source_candidates": list(audit_result["source_candidates"]),
        "media_candidates": list(audit_result["media_candidates"]),
    }
    body["plan_sha256"] = _plan_digest(body)
    return body


def _validate_candidate_record(
    value: object,
    expected_kind: str,
    repo: Path,
    library: Path,
    created_ns: int,
    ttl_days: int,
) -> dict[str, object]:
    keys = {"kind", "path", "dev", "ino", "size", "mtime_ns", "ctime_ns", "sha256"}
    if not isinstance(value, dict) or set(value) != keys or value.get("kind") != expected_kind:
        raise MaintenanceError("plan candidate has an invalid schema")
    relative = value.get("path")
    path = _safe_relative(relative)  # type: ignore[arg-type]
    parts = path.parts
    if expected_kind == "source_bytecode":
        if not _source_path_allowed(str(relative)):
            raise MaintenanceError("plan source candidate is outside owned __pycache__ bytecode directories")
    else:
        if not CACHE_NAME_RE.fullmatch(parts[-1]):
            raise MaintenanceError("plan media candidate filename is not allowlisted")
        if not ((len(parts) == 2 and parts[0] == "cache") or
                (len(parts) == 4 and parts[0] == "projects" and PROJECT_ID_RE.fullmatch(parts[1]) and parts[2] == "cache")):
            raise MaintenanceError("plan media candidate is outside library cache directories")
    for field in ("dev", "ino", "size"):
        if isinstance(value[field], bool) or not isinstance(value[field], int) or value[field] < 0:
            raise MaintenanceError(f"plan candidate has invalid {field}")
    for field in ("mtime_ns", "ctime_ns"):
        if isinstance(value[field], bool) or not isinstance(value[field], int):
            raise MaintenanceError(f"plan candidate has invalid {field}")
    digest = value["sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise MaintenanceError("plan candidate has invalid SHA-256")
    if int(value["mtime_ns"]) > created_ns - ttl_days * 24 * 60 * 60 * 1_000_000_000:
        raise MaintenanceError("plan includes a file younger than its TTL")
    return dict(value)


def validate_plan(
    value: object,
    *,
    repo: Path,
    library: Path,
    now_ns: int | None = None,
) -> dict[str, object]:
    if not isinstance(value, dict):
        raise MaintenanceError("plan must be a JSON object")
    expected = {
        "version", "policy", "created_at_ns", "expires_at_ns", "repo_root", "library_root",
        "ttl_days", "max_bytes", "protected_projects", "source_candidates", "media_candidates", "plan_sha256",
    }
    if set(value) != expected:
        raise MaintenanceError("plan schema does not match the current maintenance policy")
    digest = value.get("plan_sha256")
    body = {key: child for key, child in value.items() if key != "plan_sha256"}
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or _plan_digest(body) != digest:
        raise MaintenanceError("plan integrity digest does not match; create a fresh plan")
    if type(value["version"]) is not int or value["version"] != 1 or value["policy"] != POLICY:
        raise MaintenanceError("plan version or policy is unsupported")
    repo = _absolute(repo)
    library = _absolute(library)
    if value["repo_root"] != str(repo) or value["library_root"] != str(library):
        raise MaintenanceError("plan roots do not match the selected repository and library")
    created = value["created_at_ns"]
    expires = value["expires_at_ns"]
    if type(created) is not int or type(expires) is not int or expires <= created or expires - created > MAX_PLAN_AGE_NS:
        raise MaintenanceError("plan has an invalid expiry interval")
    now_ns = time.time_ns() if now_ns is None else now_ns
    if created > now_ns + 60 * 1_000_000_000 or now_ns > expires:
        raise MaintenanceError("plan is expired or has a future creation time")
    ttl_days = value["ttl_days"]
    max_bytes = value["max_bytes"]
    if type(ttl_days) is not int or not DEFAULT_TTL_DAYS <= ttl_days <= MAX_TTL_DAYS:
        raise MaintenanceError("plan TTL is outside policy bounds")
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_ALLOWED_BYTES:
        raise MaintenanceError("plan byte budget is outside policy bounds")
    protected = value["protected_projects"]
    if not isinstance(protected, list) or len(protected) > 10_000:
        raise MaintenanceError("plan protected-project list is invalid")
    seen_protected: set[str] = set()
    for ident in protected:
        if not isinstance(ident, str) or not (ident == "legacy" or PROJECT_ID_RE.fullmatch(ident)) or ident in seen_protected:
            raise MaintenanceError("plan protected-project list contains an invalid id")
        seen_protected.add(ident)
    all_candidates: list[dict[str, object]] = []
    paths: set[tuple[str, str]] = set()
    for key, kind in (("source_candidates", "source_bytecode"), ("media_candidates", "media_cache")):
        items = value[key]
        if not isinstance(items, list) or len(items) > MAX_CANDIDATES:
            raise MaintenanceError("plan candidate list is invalid or over the candidate cap")
        for item in items:
            candidate = _validate_candidate_record(item, kind, repo, library, created, ttl_days)
            marker = (kind, str(candidate["path"]))
            if marker in paths:
                raise MaintenanceError("plan contains duplicate candidates")
            paths.add(marker)
            all_candidates.append(candidate)
    if sum(int(item["size"]) for item in all_candidates) > max_bytes:
        raise MaintenanceError("plan candidates exceed the byte budget")
    return value


def load_plan(path: Path, *, repo: Path, library: Path, now_ns: int | None = None) -> dict[str, object]:
    path = _absolute(path)
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_PLAN_FILE_BYTES:
        raise MaintenanceError("plan file must be a regular JSON file under 4 MiB")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or opened.st_size > MAX_PLAN_FILE_BYTES or not _same_stat(st, os.stat(path, follow_symlinks=False)):
            raise MaintenanceError("plan file changed while it was opened")
        raw = b""
        while len(raw) <= MAX_PLAN_FILE_BYTES:
            block = os.read(fd, 64 * 1024)
            if not block:
                break
            raw += block
        if len(raw) > MAX_PLAN_FILE_BYTES:
            raise MaintenanceError("plan file exceeds 4 MiB")
    finally:
        os.close(fd)
    try:
        value = _load_json_bytes(raw)
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise MaintenanceError(f"plan JSON is malformed: {exc}") from exc
    return validate_plan(value, repo=repo, library=library, now_ns=now_ns)


def _open_lock(root: Path, relative: str, *, create: bool) -> tuple[int, str | None]:
    parts = _safe_relative(relative).parts
    if not parts:
        return -1, "empty lock path"
    try:
        parent_fd = _open_directory(root, tuple(parts[:-1]))
    except OSError as exc:
        return -1, f"lock directory unavailable: {exc}"
    fd = -1
    try:
        flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        if create:
            flags |= os.O_CREAT
        try:
            fd = os.open(parts[-1], flags, 0o600, dir_fd=parent_fd)
        except OSError as exc:
            return -1, f"lock file unavailable: {exc}"
        st = os.fstat(fd)
        named = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or not _same_stat(st, named):
            os.close(fd)
            fd = -1
            return -1, "lock file is not a single-link regular file"
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            fd = -1
            return -1, "busy: FilmEditor workspace lock is held"
        except OSError as exc:
            os.close(fd)
            fd = -1
            return -1, f"lock acquisition failed: {exc}"
        named_after_lock = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
        if not _same_stat(st, named_after_lock):
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
            fd = -1
            return -1, "lock file changed while it was acquired"
        return fd, None
    except BaseException:
        if fd >= 0:
            os.close(fd)
        raise
    finally:
        os.close(parent_fd)


def _close_locks(fds: list[int]) -> None:
    for fd in reversed(fds):
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass


def _command_runs_media_work(command: str) -> bool:
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError:
        return False
    if not tokens:
        return False
    executable = Path(tokens[0]).name.casefold()
    if executable in SHELL_BASENAMES:
        if "-c" not in tokens:
            return False
        index = tokens.index("-c")
        if index + 1 >= len(tokens):
            return False
        return _command_runs_media_work(tokens[index + 1])
    if executable in PROCESS_BASENAMES or executable.casefold().startswith("shotcut"):
        return True
    if executable in PYTHON_BASENAMES or executable.startswith("python"):
        for token in tokens[1:]:
            base = Path(token).name.casefold()
            if base in {"app.py", "server.py"} or token in {"film.server", "film.server:main"}:
                return True
        return False
    if executable in {"node", "nodejs"}:
        return any(Path(token).name.casefold() == "hyperframes" for token in tokens[1:])
    return False


def _active_workspace_processes(library: Path) -> list[dict[str, object]]:
    ps = shutil.which("ps")
    if not ps:
        raise MaintenanceError("process check unavailable: ps was not found")
    completed = subprocess.run([ps, "-axo", "pid=,command="], capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise MaintenanceError("process check failed; media cleanup is deferred")
    if len(completed.stdout) > 16 * 1024 * 1024:
        raise MaintenanceError("process check output exceeded its bound")
    match_paths = {str(library), os.path.realpath(library)}
    found: list[dict[str, object]] = []
    for line in completed.stdout.splitlines():
        fields = line.strip().split(None, 1)
        if len(fields) != 2:
            continue
        try:
            pid = int(fields[0])
        except ValueError:
            continue
        command = fields[1]
        if pid == os.getpid() or not any(path and path in command for path in match_paths):
            continue
        if _command_runs_media_work(command):
            try:
                tokens = shlex.split(command, posix=True)
                name = Path(tokens[0]).name if tokens else "unknown"
            except ValueError:
                name = "unknown"
            found.append({"pid": pid, "process": name[:80]})
    return found


def _lsof_open_paths(paths: list[Path]) -> set[str]:
    executable = shutil.which("lsof") or ("/usr/sbin/lsof" if Path("/usr/sbin/lsof").is_file() else None)
    if not executable:
        raise MaintenanceError("open-file check unavailable: lsof was not found")
    open_paths: set[str] = set()
    for offset in range(0, len(paths), 64):
        chunk = paths[offset:offset + 64]
        completed = subprocess.run(
            [executable, "-Fn", "--", *(str(path) for path in chunk)],
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode not in (0, 1):
            raise MaintenanceError("open-file check failed; media cleanup is deferred")
        if len(completed.stdout) > 1024 * 1024:
            raise MaintenanceError("open-file check output exceeded its bound")
        if completed.returncode == 1:
            if completed.stdout.strip():
                raise MaintenanceError("lsof returned an inconsistent no-match result")
            continue
        parsed = {line[1:] for line in completed.stdout.splitlines() if line.startswith("n")}
        if not parsed:
            raise MaintenanceError("lsof returned an unrecognized open-file result")
        chunk_names = {str(path) for path in chunk}
        if not parsed <= chunk_names:
            # If the format is unexpected, treat the whole chunk as open.
            open_paths.update(chunk_names)
        else:
            open_paths.update(parsed)
    return open_paths


def _workspace_roots_for_references(library: Path, issues: list[str]) -> list[tuple[str, Path]]:
    roots = _project_roots(library, issues)
    if any("project directory" in issue or "project entry" in issue for issue in issues):
        raise MaintenanceError("project roots could not be fully enumerated")
    return roots


def _walk_reference_files(root: Path, relative_dir: str, suffixes: set[str]) -> list[Path]:
    directory = root / relative_dir
    try:
        st = os.lstat(directory)
    except FileNotFoundError:
        return []
    if not stat.S_ISDIR(st.st_mode):
        raise MaintenanceError(f"reference directory is not a real directory: {relative_dir}")
    result: list[Path] = []
    stack = [PurePosixPath(relative_dir)]
    while stack:
        current_rel = stack.pop()
        directory_fd = _open_directory(root, current_rel.parts)
        try:
            with os.scandir(os.dup(directory_fd)) as entries:
                for entry in entries:
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISLNK(info.st_mode):
                        # Any link in a reference tree could hide a reference
                        # from this bounded scan, so require a fresh safe scan.
                        raise MaintenanceError(f"reference scan encountered a symlink: {(current_rel / entry.name).as_posix()}")
                    child_rel = current_rel / entry.name
                    if stat.S_ISDIR(info.st_mode):
                        stack.append(child_rel)
                    elif stat.S_ISREG(info.st_mode) and Path(entry.name).suffix.casefold() in suffixes:
                        result.append(root / Path(*child_rel.parts))
                        if len(result) > MAX_REFERENCE_FILES:
                            raise MaintenanceError("reference file count exceeded its bound")
        finally:
            os.close(directory_fd)
    return result


def _read_reference_file(path: Path, root: Path, total: list[int]) -> bytes:
    relative = path.relative_to(root).as_posix()
    info = _lstat_relative(root, relative)
    if info.st_size > MAX_REFERENCE_FILE_BYTES:
        raise MaintenanceError(f"reference file exceeds 32 MiB: {relative}")
    if total[0] + info.st_size > MAX_REFERENCE_SCAN_BYTES:
        raise MaintenanceError("reference scan exceeded 256 MiB")
    fingerprint = _fingerprint_at(root, relative)
    size = int(fingerprint["size"])
    if size > MAX_REFERENCE_FILE_BYTES:
        raise MaintenanceError(f"reference file exceeds 32 MiB: {relative}")
    total[0] += size
    if total[0] > MAX_REFERENCE_SCAN_BYTES:
        raise MaintenanceError("reference scan exceeded 256 MiB")
    # The bounded fingerprint has already read the bytes once. Reopen without
    # following links for decoding; check the same content fingerprint again.
    parts = _safe_relative(relative).parts
    parent_fd = _open_directory(root, tuple(parts[:-1]))
    fd = -1
    try:
        fd = os.open(parts[-1], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=parent_fd)
        before = os.fstat(fd)
        chunks: list[bytes] = []
        while True:
            block = os.read(fd, min(1024 * 1024, MAX_REFERENCE_FILE_BYTES + 1 - sum(map(len, chunks))))
            if not block:
                break
            chunks.append(block)
            if sum(map(len, chunks)) > MAX_REFERENCE_FILE_BYTES:
                raise MaintenanceError(f"reference file exceeds 32 MiB: {relative}")
        after = os.fstat(fd)
        if not _same_stat(before, after) or _stat_fingerprint(after) != {k: fingerprint[k] for k in ("dev", "ino", "size", "mtime_ns", "ctime_ns")}:
            raise MaintenanceError(f"reference file changed while being read: {relative}")
        return b"".join(chunks)
    finally:
        if fd >= 0:
            os.close(fd)
        os.close(parent_fd)


def _json_strings(value: object):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for child in value:
            yield from _json_strings(child)
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from _json_strings(key)
            yield from _json_strings(child)


def _xml_strings(root: ET.Element):
    for element in root.iter():
        for value in element.attrib.values():
            yield value
        if element.text:
            yield element.text


def _scan_references(library: Path, candidate_paths: list[str]) -> set[str]:
    if not candidate_paths:
        return set()
    issues: list[str] = []
    roots = _workspace_roots_for_references(library, issues)
    referenced: set[str] = set()
    total = [0]
    by_basename: dict[str, set[str]] = {}
    for relative in candidate_paths:
        basename = PurePosixPath(_safe_relative(relative).as_posix()).name.casefold()
        by_basename.setdefault(basename, set()).add(relative)
    # Cache names are simple and bounded; matching all names in one expression
    # avoids rescanning up to 256 MiB once per candidate. Boundaries avoid
    # treating frame-...-1.png as a reference inside frame-...-10.png.
    alternatives = "|".join(
        re.escape(name) for name in sorted(by_basename, key=lambda value: (-len(value), value))
    )
    basename_re = re.compile(rf"(?<![A-Za-z0-9_.-])(?:{alternatives})(?![A-Za-z0-9_.-])", re.IGNORECASE)
    for _, workspace in roots:
        try:
            root_st = os.lstat(workspace)
            if not stat.S_ISDIR(root_st.st_mode):
                raise MaintenanceError(f"workspace root is not a real directory: {workspace}")
            project_json = workspace / "project.json"
            project_json_st = os.lstat(project_json)
            if not stat.S_ISREG(project_json_st.st_mode):
                raise MaintenanceError(f"project.json is not a regular file: {workspace}")
            reference_files = [project_json]
            reference_files += _walk_reference_files(workspace, "edits", {".mlt"})
            reference_files += _walk_reference_files(workspace, ".film", REFERENCE_TEXT_SUFFIXES)
            reference_files += _walk_reference_files(workspace, "scenes", REFERENCE_TEXT_SUFFIXES)
            if len(reference_files) > MAX_REFERENCE_FILES:
                raise MaintenanceError("reference file count exceeded its bound")
            uncertain_scene = False
            for file_path in reference_files:
                raw = _read_reference_file(file_path, workspace, total)
                suffix = file_path.suffix.casefold()
                relative_file = file_path.relative_to(workspace)
                is_scene_file = relative_file.parts[0] == "scenes" or relative_file.parts[:2] == (".film", "scene-renders")
                if suffix in {".mlt", ".xml", ".svg"}:
                    try:
                        tree = ET.fromstring(raw)
                    except ET.ParseError as exc:
                        raise MaintenanceError(f"malformed XML reference file: {relative_file}") from exc
                    strings = list(_xml_strings(tree))
                elif suffix == ".json":
                    try:
                        decoded = _load_json_bytes(raw)
                    except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
                        raise MaintenanceError(f"malformed JSON reference file: {relative_file}: {exc}") from exc
                    strings = list(_json_strings(decoded))
                elif suffix in {".jsonl", ".ndjson"}:
                    strings = []
                    try:
                        for line_number, line in enumerate(raw.splitlines(), start=1):
                            if line.strip():
                                decoded = _load_json_bytes(line)
                                strings.extend(_json_strings(decoded))
                    except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
                        raise MaintenanceError(
                            f"malformed JSON-lines reference file: {relative_file}:{line_number}: {exc}"
                        ) from exc
                else:
                    try:
                        text = raw.decode("utf-8")
                    except UnicodeDecodeError as exc:
                        raise MaintenanceError(f"reference text is not UTF-8: {relative_file}") from exc
                    strings = [text]

                if is_scene_file and raw.strip():
                    if suffix in {".js", ".mjs", ".cjs"} or (
                        suffix in {".html", ".htm"} and re.search(r"<script\b", raw.decode("utf-8", "strict"), re.IGNORECASE)
                    ):
                        # Script can construct runtime paths that are not
                        # recoverable by a static basename scan, including
                        # cross-project paths. Retain all library candidates.
                        uncertain_scene = True

                for string in strings:
                    if not isinstance(string, str) or len(string) > MAX_REFERENCE_FILE_BYTES:
                        continue
                    searchable = unquote(string).casefold()
                    for match in basename_re.finditer(searchable):
                        referenced.update(by_basename[match.group(0).casefold()])
            if uncertain_scene:
                referenced.update(candidate_paths)
        except FileNotFoundError as exc:
            raise MaintenanceError(f"required project reference store is missing under {workspace}") from exc
        except OSError as exc:
            raise MaintenanceError(f"reference scan failed under {workspace}: {exc}") from exc
    return referenced


def _remove_one(root: Path, candidate: dict[str, object]) -> tuple[bool, str, int]:
    relative = str(candidate["path"])
    parts = _safe_relative(relative).parts
    parent_fd = _open_directory(root, tuple(parts[:-1]))
    fd = -1
    try:
        fd = os.open(parts[-1], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=parent_fd)
        before = os.fstat(fd)
        named = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or not _same_stat(before, named):
            return False, "candidate is no longer a single-link regular file", 0
        digest = hashlib.sha256()
        while True:
            block = os.read(fd, 1024 * 1024)
            if not block:
                break
            digest.update(block)
        after = os.fstat(fd)
        named_after = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
        if not _same_stat(before, after) or not _same_stat(after, named_after):
            return False, "candidate changed during final verification", 0
        current = _stat_fingerprint(after)
        for key in ("dev", "ino", "size", "mtime_ns", "ctime_ns"):
            if current[key] != candidate[key]:
                return False, f"candidate fingerprint changed ({key})", 0
        if digest.hexdigest() != candidate["sha256"]:
            return False, "candidate SHA-256 changed", 0
        # Check the name again immediately before unlink. The open parent fd
        # pins the directory and all traversed parents were opened O_NOFOLLOW.
        named_final = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
        if not _same_stat(after, named_final):
            return False, "candidate path changed before removal", 0
        size = int(after.st_size)
        os.unlink(parts[-1], dir_fd=parent_fd)
        return True, "removed", size
    except FileNotFoundError:
        return False, "candidate is missing", 0
    except (OSError, MaintenanceError) as exc:
        return False, f"candidate could not be safely removed: {exc}", 0
    finally:
        if fd >= 0:
            os.close(fd)
        os.close(parent_fd)


def _candidate_currently_eligible(
    root: Path, candidate: dict[str, object], cutoff_ns: int, protected: set[str]
) -> tuple[bool, str]:
    relative = str(candidate["path"])
    if candidate["kind"] == "media_cache":
        try:
            project_id = _media_project_id(relative)
        except MaintenanceError as exc:
            return False, str(exc)
        if project_id in protected:
            return False, "project is protected by current policy"
        parts = _safe_relative(relative).parts
        try:
            st = _lstat_relative(root, relative)
        except (OSError, MaintenanceError) as exc:
            return False, f"candidate path is unsafe or missing: {exc}"
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return False, "candidate is no longer a single-link regular file"
        if not CACHE_NAME_RE.fullmatch(parts[-1]) or st.st_mtime_ns > cutoff_ns:
            return False, "candidate no longer meets cache filename or TTL policy"
        # The directory shape is checked separately here so a cache moved to
        # an unexpected nested location cannot pass via the filename alone.
        if not ((len(parts) == 2 and parts[0] == "cache") or
                (len(parts) == 4 and parts[0] == "projects" and parts[2] == "cache")):
            return False, "candidate is outside the cache directory policy"
        return True, "eligible"
    try:
        if not _source_path_allowed(relative):
            return False, "source path is outside the bytecode filename policy"
        st = _lstat_relative(root, relative)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return False, "source bytecode is no longer a single-link regular file"
        if st.st_mtime_ns > cutoff_ns:
            return False, "source bytecode no longer meets TTL policy"
        return True, "eligible"
    except (OSError, MaintenanceError) as exc:
        return False, f"source path is unsafe or missing: {exc}"


def apply_plan(
    plan: dict[str, object],
    *,
    repo: Path,
    library: Path,
    apply: bool,
    extra_protected: set[str] | None = None,
    protected_file: Path | None = None,
    now_ns: int | None = None,
    process_probe=None,
    lsof_probe=None,
) -> dict[str, object]:
    repo = _absolute(repo)
    library = _absolute(library)
    now_ns = time.time_ns() if now_ns is None else now_ns
    plan = validate_plan(plan, repo=repo, library=library, now_ns=now_ns)
    source_items = list(plan["source_candidates"])
    media_items = list(plan["media_candidates"])
    result_items: list[dict[str, object]] = []
    report: dict[str, object] = {
        "policy": POLICY,
        "applied": bool(apply),
        "plan_sha256": plan["plan_sha256"],
        "repo_root": str(repo),
        "library_root": str(library),
        "removed_files": 0,
        "removed_bytes": 0,
        "files": result_items,
        "deferred": [],
        "errors": [],
    }
    if not apply:
        report["files"] = [
            {"path": item["path"], "kind": item["kind"], "status": "planned", "size": item["size"]}
            for item in (source_items + media_items)
        ]
        report["planned_bytes"] = sum(int(item["size"]) for item in source_items + media_items)
        return report

    protected = set(plan["protected_projects"])
    protected.update(extra_protected or ())
    if protected_file is not None:
        try:
            protected.update(_read_protected_ids(protected_file))
        except (OSError, MaintenanceError) as exc:
            report["deferred"].append({"kind": "media_cache", "reason": f"protected-projects configuration could not be verified: {exc}"})
            media_items = []
    issues: list[str] = []
    tracked: set[str] | None = None
    try:
        tracked = _tracked_paths(repo)
    except (OSError, MaintenanceError) as exc:
        report["errors"].append(f"source bytecode cleanup blocked: {exc}")
    cutoff_ns = now_ns - int(plan["ttl_days"]) * 24 * 60 * 60 * 1_000_000_000

    # Root lock acquisition comes before any live reference-store scan.
    held_locks: list[int] = []
    project_lock_state: dict[str, str | None] = {}
    media_ready = bool(media_items)
    fresh_paths: set[str] = set()
    if media_ready:
        root_fd, root_error = _open_lock(library, ".film/server.lock", create=False)
        if root_error:
            report["deferred"].append({"kind": "media_cache", "reason": f"library editor lock unavailable: {root_error}"})
            media_ready = False
        else:
            held_locks.append(root_fd)
            by_project = sorted({_media_project_id(str(item["path"])) for item in media_items if _media_project_id(str(item["path"])) != "legacy"})
            for project_id in by_project:
                project_root = library / "projects" / project_id
                try:
                    os.lstat(project_root / ".film")
                except FileNotFoundError:
                    project_lock_state[project_id] = "project lock directory is missing"
                    continue
                except OSError as exc:
                    project_lock_state[project_id] = f"project lock directory check failed: {exc}"
                    continue
                lock_fd, lock_error = _open_lock(project_root, ".film/server.lock", create=True)
                if lock_error:
                    project_lock_state[project_id] = lock_error
                else:
                    held_locks.append(lock_fd)
                    project_lock_state[project_id] = None
            try:
                probe = process_probe or _active_workspace_processes
                active = probe(library)
                if active:
                    report["deferred"].append({
                        "kind": "media_cache",
                        "reason": "active FilmEditor or media-writer process uses this workspace",
                        "processes": active[:100],
                    })
                    media_ready = False
            except (OSError, MaintenanceError, subprocess.SubprocessError) as exc:
                report["deferred"].append({"kind": "media_cache", "reason": f"process check failed: {exc}"})
                media_ready = False
            if media_ready:
                paths = [library / str(item["path"]) for item in media_items]
                try:
                    open_probe = lsof_probe or _lsof_open_paths
                    open_paths = open_probe(paths)
                    for candidate, path in zip(media_items, paths):
                        project_id = _media_project_id(str(candidate["path"]))
                        if project_id != "legacy" and project_lock_state.get(project_id):
                            result_items.append({"path": candidate["path"], "kind": candidate["kind"], "status": "deferred", "reason": project_lock_state[project_id]})
                        elif str(path) in open_paths:
                            result_items.append({"path": candidate["path"], "kind": candidate["kind"], "status": "deferred", "reason": "file is open in another process"})
                except (OSError, MaintenanceError, subprocess.SubprocessError) as exc:
                    report["deferred"].append({"kind": "media_cache", "reason": f"open-file check failed: {exc}"})
                    media_ready = False
            if media_ready:
                try:
                    fresh_issues: list[str] = []
                    fresh_retained_ids: set[str] = set()
                    fresh = _enumerate_media(
                        library, cutoff_ns, protected, fresh_issues, fresh_retained_ids
                    )
                    if fresh_issues:
                        raise MaintenanceError("live cache policy scan found an incomplete or unsafe tree: " + fresh_issues[0])
                    protected.update(fresh_retained_ids)
                    fresh_paths = {str(item["path"]) for item in fresh}
                    reference_candidates = [
                        str(item["path"]) for item in media_items
                        if str(item["path"]) in fresh_paths
                        and not any(result.get("path") == item["path"] and result.get("status") == "deferred" for result in result_items)
                    ]
                    references = _scan_references(library, reference_candidates)
                    for relative in sorted(references):
                        result_items.append({"path": relative, "kind": "media_cache", "status": "deferred", "reason": "referenced by current project metadata or timeline"})
                except (OSError, MaintenanceError, ET.ParseError) as exc:
                    report["deferred"].append({"kind": "media_cache", "reason": f"reference scan failed closed: {exc}"})
                    media_ready = False

    try:
        # Source bytecode cleanup is independent of the media lock and may
        # proceed while the editor is running.
        for candidate in source_items:
            relative = str(candidate["path"])
            if tracked is None:
                result_items.append({"path": relative, "kind": candidate["kind"], "status": "deferred", "reason": "tracked-file status is unavailable"})
                continue
            if relative in tracked:
                result_items.append({"path": relative, "kind": candidate["kind"], "status": "deferred", "reason": "source bytecode is tracked by Git"})
                continue
            eligible, reason = _candidate_currently_eligible(repo, candidate, cutoff_ns, protected)
            if not eligible:
                result_items.append({"path": relative, "kind": candidate["kind"], "status": "skipped", "reason": reason})
                continue
            if not apply:
                continue
            removed, reason, size = _remove_one(repo, candidate)
            result_items.append({"path": relative, "kind": candidate["kind"], "status": "removed" if removed else "skipped", "reason": reason})
            if removed:
                report["removed_files"] = int(report["removed_files"]) + 1
                report["removed_bytes"] = int(report["removed_bytes"]) + size

        if media_items:
            if not media_ready:
                # Avoid a duplicate result for candidates already deferred by a
                # per-project lock or open-file probe.
                for candidate in media_items:
                    if not any(entry.get("path") == candidate["path"] for entry in result_items):
                        result_items.append({"path": candidate["path"], "kind": candidate["kind"], "status": "deferred", "reason": "media safety gate did not pass"})
            else:
                for candidate in media_items:
                    relative = str(candidate["path"])
                    if any(entry.get("path") == relative and entry.get("status") == "deferred" for entry in result_items):
                        continue
                    if relative not in fresh_paths:
                        result_items.append({
                            "path": relative,
                            "kind": candidate["kind"],
                            "status": "deferred",
                            "reason": "candidate is no longer eligible under the live cache and retention policy",
                        })
                        continue
                    eligible, reason = _candidate_currently_eligible(library, candidate, cutoff_ns, protected)
                    if not eligible:
                        result_items.append({"path": relative, "kind": candidate["kind"], "status": "skipped", "reason": reason})
                        continue
                    # A live reference scan is performed only for files still
                    # eligible and not open. The exact plan hash/fingerprint is
                    # checked again immediately before unlink.
                    if any(entry.get("path") == relative and "referenced" in str(entry.get("reason", "")) for entry in result_items):
                        continue
                    removed, reason, size = _remove_one(library, candidate)
                    result_items.append({"path": relative, "kind": candidate["kind"], "status": "removed" if removed else "skipped", "reason": reason})
                    if removed:
                        report["removed_files"] = int(report["removed_files"]) + 1
                        report["removed_bytes"] = int(report["removed_bytes"]) + size
    finally:
        _close_locks(held_locks)
    return report


def _ensure_report_dir(repo: Path) -> Path:
    repo = _absolute(repo)
    try:
        repo_st = os.lstat(repo)
    except OSError as exc:
        raise MaintenanceError(f"repository root is unavailable: {exc}") from exc
    if not stat.S_ISDIR(repo_st.st_mode):
        raise MaintenanceError("repository root is not a real directory")
    current = repo
    for name in ("reports", "maintenance"):
        current = current / name
        try:
            os.mkdir(current, 0o700)
        except FileExistsError:
            pass
        st = os.lstat(current)
        if not stat.S_ISDIR(st.st_mode):
            raise MaintenanceError(f"report directory is not a real directory: {current}")
    return current


def _write_report(repo: Path, stem: str, value: object, requested: str | None = None) -> Path:
    directory = _ensure_report_dir(repo)
    if requested:
        destination = Path(requested).expanduser()
        if not destination.is_absolute():
            destination = repo / destination
        destination = _absolute(destination)
        try:
            destination.relative_to(directory)
        except ValueError as exc:
            raise MaintenanceError("report output must stay inside reports/maintenance") from exc
        parent = destination.parent
        if not _path_is_directory(parent):
            raise MaintenanceError("report output parent must already exist under reports/maintenance")
    else:
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        destination = directory / f"{stem}-{stamp}-{uuid.uuid4().hex[:8]}.json"
    raw = _json_bytes(value)
    if len(raw) > MAX_PLAN_FILE_BYTES:
        raise MaintenanceError("report exceeds 4 MiB")
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        offset = 0
        while offset < len(raw):
            offset += os.write(fd, raw[offset:])
    finally:
        os.close(fd)
    return destination


def _reserve_report(repo: Path, stem: str, requested: str | None = None) -> tuple[Path, int]:
    """Exclusively create and hold a private report before any apply side effects."""
    repo = _absolute(repo)
    directory = _ensure_report_dir(repo)
    requested_path: Path | None = None
    if requested:
        requested_path = Path(requested).expanduser()
        if not requested_path.is_absolute():
            requested_path = repo / requested_path
        requested_path = _absolute(requested_path)
        try:
            inside = requested_path.relative_to(directory)
        except ValueError as exc:
            raise MaintenanceError("report output must stay inside reports/maintenance") from exc
        if not inside.parts:
            raise MaintenanceError("report output must name a file inside reports/maintenance")
        _safe_relative(requested_path.relative_to(repo).as_posix())

    for _attempt in range(10):
        if requested_path is not None:
            destination = requested_path
        else:
            stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
            destination = directory / f"{stem}-{stamp}-{uuid.uuid4().hex[:8]}.json"
        relative = destination.relative_to(repo)
        parts = _safe_relative(relative.as_posix()).parts
        if parts[:2] != ("reports", "maintenance"):
            raise MaintenanceError("report output must stay inside reports/maintenance")
        parent_fd = _open_directory(repo, tuple(parts[:-1]))
        fd = -1
        try:
            try:
                fd = os.open(
                    parts[-1],
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                    0o600,
                    dir_fd=parent_fd,
                )
            except FileExistsError as exc:
                if requested_path is not None:
                    raise MaintenanceError("report output already exists") from exc
                continue
            opened = os.fstat(fd)
            named = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
            if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or not _same_stat(opened, named):
                os.close(fd)
                fd = -1
                try:
                    os.unlink(parts[-1], dir_fd=parent_fd)
                except OSError:
                    pass
                raise MaintenanceError("reserved report is not a single-link regular file")
            return destination, fd
        finally:
            os.close(parent_fd)
    raise MaintenanceError("could not reserve a unique report output path")


def _write_reserved_report(fd: int, value: object) -> None:
    raw = _json_bytes(value)
    if len(raw) > MAX_APPLY_REPORT_BYTES:
        raise MaintenanceError("apply report exceeds 16 MiB")
    os.ftruncate(fd, 0)
    os.lseek(fd, 0, os.SEEK_SET)
    offset = 0
    while offset < len(raw):
        count = os.write(fd, raw[offset:])
        if count <= 0:
            raise OSError("report write made no progress")
        offset += count
    os.fsync(fd)


def _unexpected_apply_report(
    plan: dict[str, object], repo: Path, library: Path, *, apply_requested: bool, exc: Exception
) -> dict[str, object]:
    files: list[dict[str, object]] = []
    for kind, candidates, root in (
        ("source_bytecode", plan["source_candidates"], repo),
        ("media_cache", plan["media_candidates"], library),
    ):
        for candidate in candidates:
            relative = str(candidate["path"])
            try:
                _lstat_relative(root, relative)
                observed = "present_at_failure"
            except FileNotFoundError:
                observed = "missing_at_failure"
            except (OSError, MaintenanceError):
                observed = "unknown_at_failure"
            files.append({
                "path": relative,
                "kind": kind,
                "status": observed,
                "reason": "unexpected apply failure; final state does not establish whether this run removed the file",
            })
    return {
        "policy": POLICY,
        "applied": bool(apply_requested),
        "partial_outcome": bool(apply_requested),
        "plan_sha256": plan["plan_sha256"],
        "repo_root": str(repo),
        "library_root": str(library),
        "removed_files": None if apply_requested else 0,
        "removed_bytes": None if apply_requested else 0,
        "files": files,
        "deferred": [],
        "errors": [f"unexpected apply failure: {type(exc).__name__}: {exc}"[:1000]],
    }


def _summary(audit_result: dict[str, object]) -> dict[str, object]:
    sources = list(audit_result["source_candidates"])
    media = list(audit_result["media_candidates"])
    return {
        "policy": POLICY,
        "repo_root": audit_result["repo_root"],
        "library_root": audit_result["library_root"],
        "ttl_days": audit_result["ttl_days"],
        "max_bytes": audit_result["max_bytes"],
        "source_candidate_count": len(sources),
        "media_candidate_count": len(media),
        "candidate_bytes": audit_result["candidate_bytes"],
        "protected_projects": audit_result["protected_projects"],
        "issues": audit_result["issues"],
    }


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo", default=str(_default_repo()), help="source repository root")
    parser.add_argument("--library", default=str(Path.home() / "Movies" / "FilmEditor"), help="FilmEditor media library root")
    parser.add_argument("--protect-project", action="append", default=[], metavar="ID", help="protect this project id; may be repeated")
    parser.add_argument("--protected-projects-file", help="JSON protection file (default: reports/maintenance/protected-projects.json)")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("audit", "plan"):
        command = commands.add_parser(name)
        _add_common(command)
        command.add_argument("--ttl-days", type=int, default=DEFAULT_TTL_DAYS)
        command.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
        command.add_argument("--output", help="report path under reports/maintenance")
    applying = commands.add_parser("apply")
    applying.add_argument("plan", help="recorded plan JSON path")
    _add_common(applying)
    applying.add_argument("--apply", action="store_true", help="perform removals; without this flag apply is a dry run")
    applying.add_argument("--output", help="result path under reports/maintenance")
    return parser


def _resolve_common(args: argparse.Namespace) -> tuple[Path, Path, set[str], Path]:
    repo = _absolute(args.repo)
    library = _absolute(args.library)
    protected = set(args.protect_project or ())
    for ident in protected:
        if not (ident == "legacy" or PROJECT_ID_RE.fullmatch(ident)):
            raise MaintenanceError(f"invalid protected project id: {ident}")
    protected_file = _protected_config_path(repo, args.protected_projects_file)
    return repo, library, protected, protected_file


def _emit(value: object) -> None:
    sys.stdout.write(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        repo, library, extra_protected, protected_file = _resolve_common(args)
        if args.command in ("audit", "plan"):
            result = audit(
                repo,
                library,
                ttl_days=args.ttl_days,
                max_bytes=args.max_bytes,
                extra_protected=extra_protected,
                protected_file=protected_file,
            )
            if args.command == "audit":
                report_path = _write_report(repo, "audit", result, args.output)
                result["report_path"] = str(report_path)
                _emit(result)
                return 0
            plan = build_plan(result)
            plan_path = _write_report(repo, "plan", plan, args.output)
            _emit({**_summary(result), "plan_path": str(plan_path), "plan_sha256": plan["plan_sha256"], "expires_at_ns": plan["expires_at_ns"]})
            return 0
        plan = load_plan(Path(args.plan), repo=repo, library=library)
        report_path, report_fd = _reserve_report(repo, "apply", args.output)
        try:
            # A durable in-progress marker makes an interrupted run visible and
            # verifies the reserved descriptor can be written before cleanup.
            _write_reserved_report(report_fd, {
                "policy": POLICY,
                "status": "apply_in_progress",
                "applied": bool(args.apply),
                "plan_sha256": plan["plan_sha256"],
                "repo_root": str(repo),
                "library_root": str(library),
            })
            try:
                result = apply_plan(
                    plan,
                    repo=repo,
                    library=library,
                    apply=args.apply,
                    extra_protected=extra_protected,
                    protected_file=protected_file,
                )
            except Exception as exc:
                result = _unexpected_apply_report(
                    plan, repo, library, apply_requested=args.apply, exc=exc
                )
                result["report_path"] = str(report_path)
                _write_reserved_report(report_fd, result)
                _emit(result)
                return 2
            result["report_path"] = str(report_path)
            _write_reserved_report(report_fd, result)
            _emit(result)
            return 0
        finally:
            os.close(report_fd)
    except (OSError, MaintenanceError, ValueError) as exc:
        _emit({"error": str(exc), "policy": POLICY})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
