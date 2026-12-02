# app/tests/test_db_export.py
import sqlite3

from lfsr.db_export import (
    ensure_schema,
    get_export_state,
    update_export_state,
)


class TestEnsureSchema:
    def test_creates_all_tables(self, tmp_path):
        db_path = str(tmp_path / "test.sqlite")
        conn = sqlite3.connect(db_path)
        ensure_schema(conn)

        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        tables = {row[0] for row in cursor.fetchall()}
        conn.close()

        assert tables == {
            "identities",
            "versions",
            "annotations",
            "raw_results",
            "_export_state",
        }

    def test_idempotent_on_existing_schema(self, tmp_path):
        db_path = str(tmp_path / "test.sqlite")
        conn = sqlite3.connect(db_path)
        ensure_schema(conn)
        ensure_schema(conn)  # must not raise
        conn.close()


class TestExportState:
    def test_get_export_state_defaults_when_no_row(self, tmp_path):
        db_path = str(tmp_path / "test.sqlite")
        conn = sqlite3.connect(db_path)
        ensure_schema(conn)

        state = get_export_state(conn, "gf2_deg3_abcd1234")
        conn.close()

        assert state == {
            "last_version_exported": 0,
            "last_raw_results_version_exported": None,
            "last_annotation_count_exported": 0,
        }

    def test_update_then_get_roundtrips(self, tmp_path):
        db_path = str(tmp_path / "test.sqlite")
        conn = sqlite3.connect(db_path)
        ensure_schema(conn)

        update_export_state(
            conn,
            "gf2_deg3_abcd1234",
            last_version_exported=3,
            last_raw_results_version_exported=2,
            last_annotation_count_exported=5,
        )
        conn.commit()

        state = get_export_state(conn, "gf2_deg3_abcd1234")
        conn.close()

        assert state == {
            "last_version_exported": 3,
            "last_raw_results_version_exported": 2,
            "last_annotation_count_exported": 5,
        }

    def test_update_is_upsert_not_duplicate_row(self, tmp_path):
        db_path = str(tmp_path / "test.sqlite")
        conn = sqlite3.connect(db_path)
        ensure_schema(conn)

        update_export_state(
            conn,
            "gf2_deg3_abcd1234",
            last_version_exported=1,
            last_raw_results_version_exported=None,
            last_annotation_count_exported=0,
        )
        update_export_state(
            conn,
            "gf2_deg3_abcd1234",
            last_version_exported=5,
            last_raw_results_version_exported=3,
            last_annotation_count_exported=2,
        )
        conn.commit()

        cursor = conn.execute(
            "SELECT COUNT(*) FROM _export_state WHERE identity_label = ?",
            ("gf2_deg3_abcd1234",),
        )
        count = cursor.fetchone()[0]
        state = get_export_state(conn, "gf2_deg3_abcd1234")
        conn.close()

        assert count == 1
        assert state["last_version_exported"] == 5
        assert state["last_raw_results_version_exported"] == 3
