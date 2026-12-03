#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Research database export for LFSR analysis version history.

This module exports the local, file-based version history produced by
lfsr.versioning (identities, version records, annotations) into a local
SQLite database, incrementally: each export only adds rows for data
not already present, tracked via a bookkeeping table stored inside the
SQLite file itself. No external database engine is supported; this is
a local, single-file research database, consistent with the rest of
this project's local-first architecture.
"""

import sqlite3
import sys
from typing import Any, Dict, Optional

from lfsr.versioning import (
    list_annotations,
    list_identities,
    list_versions,
    load_version,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS identities (
    label TEXT PRIMARY KEY,
    hash TEXT NOT NULL,
    field_order TEXT NOT NULL,
    degree INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS versions (
    identity_label TEXT NOT NULL REFERENCES identities(label),
    version_number INTEGER NOT NULL,
    generated TEXT NOT NULL,
    algorithm TEXT,
    period_only INTEGER,
    config_field_order TEXT,
    config_degree INTEGER,
    results_field_order TEXT,
    results_lfsr_degree INTEGER,
    results_max_period INTEGER,
    results_is_primitive INTEGER,
    PRIMARY KEY (identity_label, version_number)
);

CREATE TABLE IF NOT EXISTS annotations (
    identity_label TEXT NOT NULL,
    version_number INTEGER NOT NULL,
    author TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    text TEXT NOT NULL,
    FOREIGN KEY (identity_label, version_number)
        REFERENCES versions(identity_label, version_number)
);

CREATE TABLE IF NOT EXISTS raw_results (
    identity_label TEXT NOT NULL,
    version_number INTEGER NOT NULL,
    max_period INTEGER,
    periods_sum INTEGER,
    cycle_count INTEGER,
    PRIMARY KEY (identity_label, version_number),
    FOREIGN KEY (identity_label, version_number)
        REFERENCES versions(identity_label, version_number)
);

CREATE TABLE IF NOT EXISTS _export_state (
    identity_label TEXT PRIMARY KEY,
    last_version_exported INTEGER NOT NULL DEFAULT 0,
    last_raw_results_version_exported INTEGER,
    last_annotation_count_exported INTEGER NOT NULL DEFAULT 0
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create all export tables if they don't already exist."""
    conn.executescript(SCHEMA_SQL)
    conn.commit()


def get_export_state(conn: sqlite3.Connection, identity_label: str) -> Dict[str, Any]:
    """
    Get one identity's export bookkeeping state.

    Returns defaults (all zero/None) if this identity has never been
    exported before.
    """
    cursor = conn.execute(
        "SELECT last_version_exported, last_raw_results_version_exported, "
        "last_annotation_count_exported FROM _export_state WHERE identity_label = ?",
        (identity_label,),
    )
    row = cursor.fetchone()
    if row is None:
        return {
            "last_version_exported": 0,
            "last_raw_results_version_exported": None,
            "last_annotation_count_exported": 0,
        }
    return {
        "last_version_exported": row[0],
        "last_raw_results_version_exported": row[1],
        "last_annotation_count_exported": row[2],
    }


def update_export_state(
    conn: sqlite3.Connection,
    identity_label: str,
    last_version_exported: int,
    last_raw_results_version_exported: Optional[int],
    last_annotation_count_exported: int,
) -> None:
    """Upsert one identity's export bookkeeping state."""
    conn.execute(
        """
        INSERT INTO _export_state
            (identity_label, last_version_exported,
             last_raw_results_version_exported, last_annotation_count_exported)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(identity_label) DO UPDATE SET
            last_version_exported = excluded.last_version_exported,
            last_raw_results_version_exported = excluded.last_raw_results_version_exported,
            last_annotation_count_exported = excluded.last_annotation_count_exported
        """,
        (
            identity_label,
            last_version_exported,
            last_raw_results_version_exported,
            last_annotation_count_exported,
        ),
    )


def export_to_sqlite(
    db_path: str, version_history_dir: str, include_raw_results: bool = False
) -> None:
    """
    Incrementally export the local version-history directory to SQLite.

    Each call only adds rows for data not already exported (tracked via
    the _export_state bookkeeping table inside the database file
    itself). Never deletes rows, even for an identity whose local
    directory has since disappeared.

    Args:
        db_path: Path to the SQLite database file (created if absent)
        version_history_dir: Root directory holding all identities'
            version history (e.g. ".lfsr-versions")
        include_raw_results: If True, also re-run analysis and export
            raw results for newly-exported versions (see Task 4)
    """
    conn = sqlite3.connect(db_path)
    try:
        ensure_schema(conn)

        # Sort for a deterministic export order: list_identities() comes
        # from a plain os.listdir(), whose order is filesystem-dependent
        # and not guaranteed -- a deterministic order also means a
        # partial-failure run always commits the same set of identities
        # given the same on-disk state, rather than depending on
        # directory iteration order.
        for identity_label in sorted(list_identities(base_dir=version_history_dir)):
            try:
                _export_one_identity(
                    conn, identity_label, version_history_dir, include_raw_results
                )
            except Exception as exc:
                raise ValueError(
                    f"export failed for identity '{identity_label}': {exc}"
                ) from exc
    finally:
        conn.close()


def _export_one_identity(
    conn: sqlite3.Connection,
    identity_label: str,
    version_history_dir: str,
    include_raw_results: bool,
) -> None:
    """
    Export one identity's new data and commit it.

    Commits once, at the end of this function, so that this identity's
    data rows and its _export_state bookkeeping row always stay in sync
    with each other -- but so that a LATER identity's export failure
    (raised by the caller, export_to_sqlite) does not roll back this
    identity's already-successful work.
    """
    state = get_export_state(conn, identity_label)
    versions = list_versions(identity_label, base_dir=version_history_dir)
    # Use append (on-disk) order, NOT list_annotations()'s default sorted
    # order, for incremental slicing: add_annotation() always appends to
    # annotations.json regardless of which (possibly older) version
    # number the annotation is about, so "the last N in sorted order" is
    # not the same set as "the N most-recently-appended" once an older
    # version is annotated again after newer annotations already exist.
    annotations = list_annotations(
        identity_label, base_dir=version_history_dir, sort=False
    )

    new_versions = [
        v
        for v in versions
        if v["version_metadata"]["version_number"] > state["last_version_exported"]
    ]

    if new_versions:
        _upsert_identity_row(conn, identity_label, new_versions[0])

    highest_version_exported = state["last_version_exported"]
    for record in new_versions:
        _insert_version_row(conn, identity_label, record)
        highest_version_exported = max(
            highest_version_exported, record["version_metadata"]["version_number"]
        )

    new_annotations = annotations[state["last_annotation_count_exported"] :]
    for annotation in new_annotations:
        _insert_annotation_row(conn, identity_label, annotation)

    last_raw_results_version_exported = state["last_raw_results_version_exported"]
    if include_raw_results:
        last_raw_results_version_exported = _export_raw_results(
            conn,
            identity_label,
            version_history_dir,
            highest_version_exported,
            state["last_raw_results_version_exported"],
        )

    update_export_state(
        conn,
        identity_label,
        last_version_exported=highest_version_exported,
        last_raw_results_version_exported=last_raw_results_version_exported,
        last_annotation_count_exported=len(annotations),
    )

    conn.commit()


def _export_raw_results(
    conn: sqlite3.Connection,
    identity_label: str,
    version_history_dir: str,
    highest_version_exported: int,
    last_raw_results_version_exported,
) -> int:
    """
    Backfill raw_results for every version from (last_raw_results_version_exported + 1)
    through highest_version_exported, re-running analyze_lfsr() for each.
    Returns the new high-water mark (the highest version number that was
    successfully processed, whether or not a row was inserted -- a failed
    version still counts as "processed" so it is not retried every run).
    """
    from lfsr.core import analyze_lfsr

    start = (last_raw_results_version_exported or 0) + 1
    new_high_water_mark = last_raw_results_version_exported or 0

    for version_number in range(start, highest_version_exported + 1):
        new_high_water_mark = version_number
        try:
            record = load_version(
                identity_label, version_number, base_dir=version_history_dir
            )
            config = record.get("configuration", {})
            coefficients = config["coefficients"]
            field_order = int(config["field_order"])

            (
                _seq_dict,
                _period_dict,
                max_period,
                periods_sum,
                _C,
                _CS,
                _d,
            ) = analyze_lfsr(coefficients, field_order)
            cycle_count = len(_period_dict)

            conn.execute(
                """
                INSERT INTO raw_results
                    (identity_label, version_number, max_period, periods_sum, cycle_count)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(identity_label, version_number) DO NOTHING
                """,
                (identity_label, version_number, max_period, periods_sum, cycle_count),
            )
        except Exception as exc:
            print(
                f"WARNING: raw-results re-analysis failed for "
                f"{identity_label} version {version_number}: {exc} "
                f"(this version will not be retried on future runs)",
                file=sys.stderr,
            )

    return new_high_water_mark


def _upsert_identity_row(
    conn: sqlite3.Connection, identity_label: str, sample_record: Dict[str, Any]
) -> None:
    config = sample_record.get("configuration", {})
    conn.execute(
        """
        INSERT INTO identities (label, hash, field_order, degree)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(label) DO NOTHING
        """,
        (
            identity_label,
            sample_record.get("version_metadata", {}).get("identity_key", ""),
            str(config.get("field_order", "")),
            config.get("degree", 0),
        ),
    )


def _insert_version_row(
    conn: sqlite3.Connection, identity_label: str, record: Dict[str, Any]
) -> None:
    meta = record["version_metadata"]
    config = record.get("configuration", {})
    results = record.get("results_summary", {})
    conn.execute(
        """
        INSERT INTO versions (
            identity_label, version_number, generated, algorithm, period_only,
            config_field_order, config_degree, results_field_order,
            results_lfsr_degree, results_max_period, results_is_primitive
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            identity_label,
            meta["version_number"],
            record.get("generated", ""),
            meta.get("algorithm"),
            (
                None
                if meta.get("period_only") is None
                else int(bool(meta.get("period_only")))
            ),
            str(config.get("field_order", "")),
            config.get("degree"),
            str(results.get("field_order", "")),
            results.get("lfsr_degree"),
            results.get("max_period"),
            (
                None
                if results.get("is_primitive") is None
                else int(bool(results.get("is_primitive")))
            ),
        ),
    )


def _insert_annotation_row(
    conn: sqlite3.Connection, identity_label: str, annotation: Dict[str, Any]
) -> None:
    conn.execute(
        """
        INSERT INTO annotations (identity_label, version_number, author, timestamp, text)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            identity_label,
            annotation["version"],
            annotation["author"],
            annotation["timestamp"],
            annotation["text"],
        ),
    )
