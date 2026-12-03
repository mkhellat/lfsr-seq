#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Analysis versioning for LFSR analyses.

This module provides local, file-based version history tracking for
LFSR analyses, built on top of lfsr.reproducibility's report format:
identity-key derivation (grouping runs on the same LFSR), version
record storage, diffing between versions, and rollback (re-emitting a
prior version's exact config), and per-version annotations (free-form
notes attached to a specific version number).
"""

import datetime
import hashlib
import json
import os
import re
from typing import Any, Dict, List

_VERSION_FILE_RE = re.compile(r"^v(\d+)\.json$")


def compute_identity_key(coefficients: List[int], field_order: int) -> Dict[str, str]:
    """
    Compute a deterministic identity key for an LFSR.

    Two runs on the same LFSR (same coefficients and field order) get
    the same identity key, regardless of what else differs between the
    runs (algorithm choice, flags, etc.) -- the LFSR itself is the
    grouping identity for version history.

    Args:
        coefficients: LFSR coefficient vector
        field_order: The field order (e.g. 2 for GF(2))

    Returns:
        Dict with "hash" (8 hex chars) and "label" (human-readable,
        filesystem-safe string combining field order, degree, and hash)
    """
    canonical = repr((field_order, tuple(coefficients)))
    full_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    short_hash = full_hash[:8]
    label = f"gf{field_order}_deg{len(coefficients)}_{short_hash}"
    return {"hash": short_hash, "label": label}


DEFAULT_HISTORY_DIR = ".lfsr-versions"


def get_history_dir(identity_label: str, base_dir: str = DEFAULT_HISTORY_DIR) -> str:
    """
    Get (creating if needed) the history directory for one identity.

    Args:
        identity_label: The identity's human-readable label (from
            compute_identity_key()'s "label" field)
        base_dir: Root directory holding all identities' history
            (default: ".lfsr-versions" in the current working directory)

    Returns:
        Path string to this identity's own history directory
    """
    history_dir = os.path.join(base_dir, identity_label)
    os.makedirs(history_dir, exist_ok=True)
    return history_dir


def _index_path(history_dir: str) -> str:
    return os.path.join(history_dir, "index.json")


def _existing_version_numbers(history_dir: str) -> List[int]:
    numbers = []
    for entry in os.listdir(history_dir):
        match = _VERSION_FILE_RE.match(entry)
        if match:
            numbers.append(int(match.group(1)))
    return numbers


def _read_next_version(history_dir: str) -> int:
    index_path = _index_path(history_dir)
    index_next_version = 1
    if os.path.exists(index_path):
        with open(index_path, encoding="utf-8") as f:
            try:
                index_data = json.load(f)
                index_next_version = index_data["next_version"]
            except (json.JSONDecodeError, KeyError) as exc:
                raise ValueError(
                    f"Malformed version index at '{index_path}': {exc}"
                ) from exc

    # Don't trust the index alone: if it's missing, stale, or out of sync
    # with what's actually on disk (e.g. a prior process crashed between
    # writing a version file and updating the index, or the index file
    # was deleted), fall back to the highest existing version file's
    # number + 1 so a save never collides with/overwrites a real file.
    highest_existing = max(_existing_version_numbers(history_dir), default=0)
    return max(index_next_version, highest_existing + 1)


def _write_index(history_dir: str, identity_label: str, next_version: int) -> None:
    index_path = _index_path(history_dir)
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump({"label": identity_label, "next_version": next_version}, f, indent=2)
        f.write("\n")


def save_version(
    report: Dict[str, Any],
    identity_key: Dict[str, str],
    version_metadata_extra: Dict[str, Any],
    base_dir: str = DEFAULT_HISTORY_DIR,
) -> int:
    """
    Save a new version record for an identity, returning its number.

    Args:
        report: A reproducibility-report-shaped dict (same shape as
            lfsr.reproducibility.generate_reproducibility_report()'s
            output, parsed from JSON into a dict)
        identity_key: The dict returned by compute_identity_key()
        version_metadata_extra: Extra fields merged into the written
            record's version_metadata block (e.g. algorithm, flags)
        base_dir: Root directory holding all identities' history

    Returns:
        The version number assigned to this record (1-based, sequential
        per identity)
    """
    history_dir = get_history_dir(identity_key["label"], base_dir=base_dir)
    version_number = _read_next_version(history_dir)

    record = dict(report)
    record["version_metadata"] = {
        **version_metadata_extra,
        "identity_key": identity_key["hash"],
        "version_number": version_number,
    }

    version_path = os.path.join(history_dir, f"v{version_number}.json")
    # Exclusive creation ("x"): if a version file with this number already
    # exists (stale/out-of-sync index, or a numbering collision), fail
    # loudly with FileExistsError instead of silently overwriting history.
    with open(version_path, "x", encoding="utf-8") as f:
        json.dump(record, f, indent=2, ensure_ascii=False)
        f.write("\n")

    _write_index(history_dir, identity_key["label"], version_number + 1)
    return version_number


def load_version(
    identity_label: str, version_number: int, base_dir: str = DEFAULT_HISTORY_DIR
) -> Dict[str, Any]:
    """
    Load one specific version record by number.

    Args:
        identity_label: The identity's human-readable label
        version_number: Which version to load (1-based)
        base_dir: Root directory holding all identities' history

    Returns:
        The version record as a dict

    Raises:
        FileNotFoundError: If this identity/version combination has no
            saved record
    """
    history_dir = os.path.join(base_dir, identity_label)
    version_path = os.path.join(history_dir, f"v{version_number}.json")
    if not os.path.exists(version_path):
        raise FileNotFoundError(
            f"No version {version_number} found for identity '{identity_label}' "
            f"in '{base_dir}'"
        )
    with open(version_path, encoding="utf-8") as f:
        return json.load(f)


def list_versions(
    identity_label: str, base_dir: str = DEFAULT_HISTORY_DIR
) -> List[Dict[str, Any]]:
    """
    List all version records for an identity, sorted by version number.

    Args:
        identity_label: The identity's human-readable label
        base_dir: Root directory holding all identities' history

    Returns:
        List of version record dicts, sorted by version_number
        ascending. Empty list if this identity has no history yet.
    """
    history_dir = os.path.join(base_dir, identity_label)
    if not os.path.isdir(history_dir):
        return []

    versions = []
    for entry in os.listdir(history_dir):
        if _VERSION_FILE_RE.match(entry):
            with open(os.path.join(history_dir, entry), encoding="utf-8") as f:
                versions.append(json.load(f))

    versions.sort(key=lambda v: v["version_metadata"]["version_number"])
    return versions


_DIFFABLE_METADATA_FIELDS = ("algorithm", "period_only", "cli_flags")


def _diffable_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    fields = dict(record.get("configuration", {}))
    fields.update(record.get("results_summary", {}))
    metadata = record.get("version_metadata", {})
    for key in _DIFFABLE_METADATA_FIELDS:
        if key in metadata:
            fields[key] = metadata[key]
    return fields


def diff_versions(record_a: Dict[str, Any], record_b: Dict[str, Any]) -> Dict[str, Any]:
    """
    Compare two version records' meaningful fields.

    Compares configuration, the diffable subset of version_metadata
    (algorithm, period_only, cli_flags -- NOT identity_key or
    version_number, which are never meaningful diff content), and
    results_summary. Environment/platform/timestamp fields are
    excluded, since every run has a different timestamp and that noise
    isn't analytically meaningful.

    Args:
        record_a: The "before" version record
        record_b: The "after" version record

    Returns:
        Dict with "added" (fields in b but not a), "changed" (fields in
        both, with different values, as {"from": ..., "to": ...}), and
        "removed" (fields in a but not b)
    """
    fields_a = _diffable_fields(record_a)
    fields_b = _diffable_fields(record_b)

    added = {k: v for k, v in fields_b.items() if k not in fields_a}
    removed = {k: v for k, v in fields_a.items() if k not in fields_b}
    changed = {
        k: {"from": fields_a[k], "to": fields_b[k]}
        for k in fields_a
        if k in fields_b and fields_a[k] != fields_b[k]
    }

    return {"added": added, "changed": changed, "removed": removed}


def get_version_config(record: Dict[str, Any], as_cli: bool = False) -> str:
    """
    Retrieve a prior version's exact config, for re-running it later.

    This is "rollback" in the sense of re-running the analysis as it
    was configured then -- NOT a file-system revert, and NOT a
    checkpoint/resume mechanism (LFSR analyses in this codebase are
    fast, single-process, non-interruptible computations).

    Args:
        record: A version record (as returned by load_version())
        as_cli: If False (default), return the configuration as a
            pretty-printed JSON string. If True, return a ready-to-paste
            CLI invocation string instead.

    Returns:
        Either a JSON string of the configuration, or a CLI invocation
        string. The CLI form uses a literal "<coeffs_csv_file>"
        placeholder for the first positional argument, since a version
        record stores parsed coefficients, not the original CSV file
        path -- the user must supply a real CSV file containing the
        same coefficients to actually re-run this configuration.
    """
    config = record.get("configuration", {})

    if not as_cli:
        return json.dumps(config, indent=2, ensure_ascii=False)

    metadata = record.get("version_metadata", {})
    field_order = config.get("field_order", "")

    parts = ["lfsr-seq", "<coeffs_csv_file>", str(field_order)]

    algorithm = metadata.get("algorithm")
    if algorithm and algorithm != "auto":
        parts.extend(["--algorithm", algorithm])

    if metadata.get("period_only"):
        parts.append("--period-only")

    return " ".join(parts)


def _annotations_path(history_dir: str) -> str:
    return os.path.join(history_dir, "annotations.json")


def add_annotation(
    identity_label: str,
    version_number: int,
    text: str,
    author: str,
    base_dir: str = DEFAULT_HISTORY_DIR,
) -> None:
    """
    Append one annotation to an identity's annotation log.

    Args:
        identity_label: The identity's human-readable label
        version_number: Which version this annotation is about (must
            already exist for this identity)
        text: The annotation's free-form text
        author: The annotation's author (resolved by the caller --
            this function does not resolve git config or any fallback)
        base_dir: Root directory holding all identities' history

    Raises:
        FileNotFoundError: if version_number doesn't exist for this
            identity (validated via load_version() before appending)
    """
    # Validate the version exists before writing anything -- an
    # annotation on a nonexistent version is a user error, not
    # something to silently record.
    load_version(identity_label, version_number, base_dir=base_dir)

    history_dir = get_history_dir(identity_label, base_dir=base_dir)
    annotations_path = _annotations_path(history_dir)

    annotations: List[Dict[str, Any]] = []
    if os.path.exists(annotations_path):
        with open(annotations_path, encoding="utf-8") as f:
            annotations = json.load(f)["annotations"]

    annotations.append(
        {
            "version": version_number,
            "author": author,
            "timestamp": datetime.datetime.now().isoformat(),
            "text": text,
        }
    )

    with open(annotations_path, "w", encoding="utf-8") as f:
        json.dump({"annotations": annotations}, f, indent=2, ensure_ascii=False)
        f.write("\n")


def list_annotations(
    identity_label: str, base_dir: str = DEFAULT_HISTORY_DIR, sort: bool = True
) -> List[Dict[str, Any]]:
    """
    List all annotations for an identity.

    Args:
        identity_label: The identity's human-readable label
        base_dir: Root directory holding all identities' history
        sort: If True (default), sort by (version, timestamp) -- this is
            the right order for display/query purposes, but it is NOT
            the same as "order added", since add_annotation() lets a
            caller annotate any existing version at any time (e.g. an
            older version can be annotated again after a newer version
            already has annotations). If False, return annotations in
            their raw on-disk append order instead -- the order callers
            doing count-based incremental processing (e.g. db_export.py)
            must use, since that's the only order new vs. already-seen
            annotations can be told apart by position.

    Returns:
        Empty list if this identity has no annotations.json yet.
    """
    history_dir = os.path.join(base_dir, identity_label)
    annotations_path = _annotations_path(history_dir)
    if not os.path.exists(annotations_path):
        return []

    with open(annotations_path, encoding="utf-8") as f:
        annotations = json.load(f)["annotations"]

    if sort:
        annotations.sort(key=lambda a: (a["version"], a["timestamp"]))
    return annotations


def list_identities(base_dir: str = DEFAULT_HISTORY_DIR) -> List[str]:
    """
    List all identity labels with existing version history.

    Args:
        base_dir: Root directory holding all identities' history

    Returns:
        List of identity_label strings (subdirectory names under
        base_dir). Empty list if base_dir doesn't exist or has no
        identity subdirectories yet. Does not validate that each
        subdirectory contains well-formed version files -- callers
        reading from a specific identity (load_version, list_versions,
        list_annotations) surface that validation themselves.
    """
    if not os.path.isdir(base_dir):
        return []

    return [
        entry
        for entry in os.listdir(base_dir)
        if os.path.isdir(os.path.join(base_dir, entry))
    ]
