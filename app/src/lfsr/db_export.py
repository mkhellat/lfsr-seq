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
from typing import Any, Dict, Optional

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
