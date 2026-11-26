#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Analysis versioning for LFSR analyses.

This module provides local, file-based version history tracking for
LFSR analyses, built on top of lfsr.reproducibility's report format:
identity-key derivation (grouping runs on the same LFSR), version
record storage, diffing between versions, and rollback (re-emitting a
prior version's exact config).
"""

import hashlib
import json
import os
from typing import Any, Dict, List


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


def _read_next_version(history_dir: str) -> int:
    index_path = _index_path(history_dir)
    if not os.path.exists(index_path):
        return 1
    with open(index_path, encoding="utf-8") as f:
        index_data = json.load(f)
    return index_data["next_version"]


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
        "identity_key": identity_key["hash"],
        "version_number": version_number,
        **version_metadata_extra,
    }

    version_path = os.path.join(history_dir, f"v{version_number}.json")
    with open(version_path, "w", encoding="utf-8") as f:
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
        if entry.startswith("v") and entry.endswith(".json"):
            with open(os.path.join(history_dir, entry), encoding="utf-8") as f:
                versions.append(json.load(f))

    versions.sort(key=lambda v: v["version_metadata"]["version_number"])
    return versions
