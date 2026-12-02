# app/tests/test_db_export.py
import sqlite3

from lfsr.db_export import (
    ensure_schema,
    export_to_sqlite,
    get_export_state,
    update_export_state,
)
from lfsr.versioning import add_annotation, compute_identity_key, save_version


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


class TestExportIncremental:
    def _make_history(self, base_dir, n_versions=2):
        identity_key = compute_identity_key([1, 1, 0], 2)
        report = {
            "configuration": {"field_order": "2", "degree": 3},
            "results_summary": {
                "field_order": "2",
                "lfsr_degree": 3,
                "max_period": 7,
                "is_primitive": True,
            },
        }
        for _ in range(n_versions):
            save_version(
                report,
                identity_key,
                {"algorithm": "floyd", "period_only": False, "cli_flags": []},
                base_dir=base_dir,
            )
        return identity_key

    def test_exports_identity_and_version_rows(self, tmp_path):
        history_dir = str(tmp_path / ".lfsr-versions")
        identity_key = self._make_history(history_dir, n_versions=2)
        db_path = str(tmp_path / "export.sqlite")

        export_to_sqlite(db_path, history_dir)

        conn = sqlite3.connect(db_path)
        identities = conn.execute("SELECT label FROM identities").fetchall()
        versions = conn.execute(
            "SELECT version_number FROM versions WHERE identity_label = ? "
            "ORDER BY version_number",
            (identity_key["label"],),
        ).fetchall()
        conn.close()

        assert identities == [(identity_key["label"],)]
        assert versions == [(1,), (2,)]

    def test_exports_annotations(self, tmp_path):
        history_dir = str(tmp_path / ".lfsr-versions")
        identity_key = self._make_history(history_dir, n_versions=1)
        add_annotation(
            identity_key["label"], 1, "a note", "Tester", base_dir=history_dir
        )
        db_path = str(tmp_path / "export.sqlite")

        export_to_sqlite(db_path, history_dir)

        conn = sqlite3.connect(db_path)
        rows = conn.execute(
            "SELECT author, text FROM annotations WHERE identity_label = ?",
            (identity_key["label"],),
        ).fetchall()
        conn.close()

        assert rows == [("Tester", "a note")]

    def test_second_run_only_adds_new_versions(self, tmp_path):
        history_dir = str(tmp_path / ".lfsr-versions")
        identity_key = self._make_history(history_dir, n_versions=2)
        db_path = str(tmp_path / "export.sqlite")

        export_to_sqlite(db_path, history_dir)

        # Add a 3rd version after the first export.
        report = {
            "configuration": {"field_order": "2", "degree": 3},
            "results_summary": {
                "field_order": "2",
                "lfsr_degree": 3,
                "max_period": 7,
                "is_primitive": True,
            },
        }
        save_version(
            report,
            identity_key,
            {"algorithm": "brent", "period_only": False, "cli_flags": []},
            base_dir=history_dir,
        )

        export_to_sqlite(db_path, history_dir)

        conn = sqlite3.connect(db_path)
        versions = conn.execute(
            "SELECT version_number FROM versions WHERE identity_label = ? "
            "ORDER BY version_number",
            (identity_key["label"],),
        ).fetchall()
        conn.close()

        assert versions == [(1,), (2,), (3,)]

    def test_second_run_does_not_duplicate_existing_versions(self, tmp_path):
        history_dir = str(tmp_path / ".lfsr-versions")
        identity_key = self._make_history(history_dir, n_versions=2)
        db_path = str(tmp_path / "export.sqlite")

        export_to_sqlite(db_path, history_dir)
        export_to_sqlite(db_path, history_dir)  # no new data, run again

        conn = sqlite3.connect(db_path)
        count = conn.execute(
            "SELECT COUNT(*) FROM versions WHERE identity_label = ?",
            (identity_key["label"],),
        ).fetchone()[0]
        conn.close()

        assert count == 2

    def test_updates_export_state_after_export(self, tmp_path):
        history_dir = str(tmp_path / ".lfsr-versions")
        identity_key = self._make_history(history_dir, n_versions=2)
        add_annotation(identity_key["label"], 1, "note", "Tester", base_dir=history_dir)
        db_path = str(tmp_path / "export.sqlite")

        export_to_sqlite(db_path, history_dir)

        conn = sqlite3.connect(db_path)
        row = conn.execute(
            "SELECT last_version_exported, last_annotation_count_exported "
            "FROM _export_state WHERE identity_label = ?",
            (identity_key["label"],),
        ).fetchone()
        conn.close()

        assert row == (2, 1)

    def test_empty_history_dir_exports_empty_database(self, tmp_path):
        history_dir = str(tmp_path / ".lfsr-versions")  # never created
        db_path = str(tmp_path / "export.sqlite")

        export_to_sqlite(db_path, history_dir)  # must not raise

        conn = sqlite3.connect(db_path)
        identities = conn.execute("SELECT COUNT(*) FROM identities").fetchone()[0]
        conn.close()

        assert identities == 0

    def test_does_not_delete_rows_for_identity_whose_dir_later_disappears(
        self, tmp_path
    ):
        history_dir = tmp_path / ".lfsr-versions"
        identity_key = self._make_history(str(history_dir), n_versions=1)
        db_path = str(tmp_path / "export.sqlite")

        export_to_sqlite(db_path, str(history_dir))

        # Simulate the identity's local directory being removed entirely.
        import shutil

        shutil.rmtree(str(history_dir / identity_key["label"]))

        export_to_sqlite(db_path, str(history_dir))  # must not raise or delete rows

        conn = sqlite3.connect(db_path)
        count = conn.execute(
            "SELECT COUNT(*) FROM versions WHERE identity_label = ?",
            (identity_key["label"],),
        ).fetchone()[0]
        conn.close()

        assert count == 1


class TestRawResultsExport:
    def _make_history_with_real_coefficients(self, base_dir):
        # Use a real, small LFSR (GF(2), degree 3, [1,1,0]) so analyze_lfsr()
        # genuinely runs end to end, not a fabricated config.
        identity_key = compute_identity_key([1, 1, 0], 2)
        report = {
            "configuration": {
                "coefficients": [1, 1, 0],
                "field_order": "2",
                "degree": 3,
            },
            "results_summary": {
                "field_order": "2",
                "lfsr_degree": 3,
                "max_period": 7,
                "is_primitive": True,
            },
        }
        save_version(
            report,
            identity_key,
            {"algorithm": "floyd", "period_only": False, "cli_flags": []},
            base_dir=base_dir,
        )
        return identity_key

    def test_raw_results_populated_when_flag_set(self, tmp_path):
        history_dir = str(tmp_path / ".lfsr-versions")
        identity_key = self._make_history_with_real_coefficients(history_dir)
        db_path = str(tmp_path / "export.sqlite")

        export_to_sqlite(db_path, history_dir, include_raw_results=True)

        conn = sqlite3.connect(db_path)
        row = conn.execute(
            "SELECT max_period FROM raw_results WHERE identity_label = ? "
            "AND version_number = 1",
            (identity_key["label"],),
        ).fetchone()
        conn.close()

        assert row is not None
        assert row[0] == 7  # GF(2) degree 3 primitive LFSR has max period 2^3-1=7

    def test_raw_results_not_populated_when_flag_unset(self, tmp_path):
        history_dir = str(tmp_path / ".lfsr-versions")
        self._make_history_with_real_coefficients(history_dir)
        db_path = str(tmp_path / "export.sqlite")

        export_to_sqlite(db_path, history_dir, include_raw_results=False)

        conn = sqlite3.connect(db_path)
        count = conn.execute("SELECT COUNT(*) FROM raw_results").fetchone()[0]
        conn.close()

        assert count == 0

    def test_backfill_raw_results_on_later_run_with_flag(self, tmp_path):
        # First export WITHOUT raw results, then a later export WITH the
        # flag must backfill raw_results for the already-exported version,
        # per the design's independent last_raw_results_version_exported marker.
        history_dir = str(tmp_path / ".lfsr-versions")
        identity_key = self._make_history_with_real_coefficients(history_dir)
        db_path = str(tmp_path / "export.sqlite")

        export_to_sqlite(db_path, history_dir, include_raw_results=False)
        export_to_sqlite(db_path, history_dir, include_raw_results=True)

        conn = sqlite3.connect(db_path)
        row = conn.execute(
            "SELECT max_period FROM raw_results WHERE identity_label = ? "
            "AND version_number = 1",
            (identity_key["label"],),
        ).fetchone()
        conn.close()

        assert row is not None

    def test_raw_results_failure_for_one_version_does_not_abort_export(
        self, tmp_path, capsys
    ):
        history_dir = str(tmp_path / ".lfsr-versions")
        identity_key = compute_identity_key([1, 1, 0], 2)
        # A configuration missing "coefficients" entirely -- re-analysis
        # must fail cleanly for this version without crashing the export.
        bad_report = {
            "configuration": {"field_order": "2", "degree": 3},
            "results_summary": {"max_period": 7},
        }
        save_version(
            bad_report,
            identity_key,
            {"algorithm": "floyd", "period_only": False, "cli_flags": []},
            base_dir=history_dir,
        )
        db_path = str(tmp_path / "export.sqlite")

        export_to_sqlite(
            db_path, history_dir, include_raw_results=True
        )  # must not raise

        captured = capsys.readouterr()
        assert "WARNING" in captured.err
        assert identity_key["label"] in captured.err

        conn = sqlite3.connect(db_path)
        version_count = conn.execute(
            "SELECT COUNT(*) FROM versions WHERE identity_label = ?",
            (identity_key["label"],),
        ).fetchone()[0]
        raw_count = conn.execute("SELECT COUNT(*) FROM raw_results").fetchone()[0]
        conn.close()

        assert version_count == 1  # the version row itself still exported
        assert raw_count == 0  # but no raw_results row for the failed version
