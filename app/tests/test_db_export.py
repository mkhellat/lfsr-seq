# app/tests/test_db_export.py
import os
import sqlite3

import pytest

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

    def test_reannotating_an_older_version_is_not_lost_or_duplicated(self, tmp_path):
        # Regression test for the whole-branch review's Finding 1:
        # list_annotations() returns entries sorted by (version,
        # timestamp), but add_annotation() always APPENDS to
        # annotations.json regardless of which version the new
        # annotation is about. Annotating an older version again, after
        # a newer version already has annotations, inserts the new
        # annotation into the MIDDLE of the sorted list -- so naive
        # count-based slicing of the sorted list ("last K entries")
        # both loses the genuinely new annotation and re-exports a
        # duplicate of an already-exported one. Exercise that exact
        # scenario end to end: save v1, v2; annotate v1 ("A"), annotate
        # v2 ("B"); export; annotate v1 again ("C"); export again.
        history_dir = str(tmp_path / ".lfsr-versions")
        identity_key = self._make_history(history_dir, n_versions=2)
        db_path = str(tmp_path / "export.sqlite")

        add_annotation(identity_key["label"], 1, "A", "Tester", base_dir=history_dir)
        add_annotation(identity_key["label"], 2, "B", "Tester", base_dir=history_dir)
        export_to_sqlite(db_path, history_dir)

        # Annotate the OLDER version again -- appended on disk, but
        # sorts BEFORE "B" in (version, timestamp) order.
        add_annotation(identity_key["label"], 1, "C", "Tester", base_dir=history_dir)
        export_to_sqlite(db_path, history_dir)

        conn = sqlite3.connect(db_path)
        rows = conn.execute(
            "SELECT text FROM annotations WHERE identity_label = ? ORDER BY text",
            (identity_key["label"],),
        ).fetchall()
        conn.close()

        texts = [r[0] for r in rows]
        assert len(texts) == 3  # no loss, no duplication
        assert sorted(texts) == ["A", "B", "C"]
        assert texts.count("A") == 1
        assert texts.count("B") == 1
        assert texts.count("C") == 1

    def test_multiple_identities_exported_in_one_run_no_cross_contamination(
        self, tmp_path
    ):
        history_dir = str(tmp_path / ".lfsr-versions")
        identity_a = self._make_history(history_dir, n_versions=2)

        identity_b_key = compute_identity_key([1, 0, 1, 1], 2)
        report_b = {
            "configuration": {"field_order": "2", "degree": 4},
            "results_summary": {
                "field_order": "2",
                "lfsr_degree": 4,
                "max_period": 15,
                "is_primitive": True,
            },
        }
        save_version(
            report_b,
            identity_b_key,
            {"algorithm": "floyd", "period_only": False, "cli_flags": []},
            base_dir=history_dir,
        )
        db_path = str(tmp_path / "export.sqlite")

        export_to_sqlite(db_path, history_dir)

        conn = sqlite3.connect(db_path)
        identities = {
            row[0] for row in conn.execute("SELECT label FROM identities").fetchall()
        }
        versions_a = conn.execute(
            "SELECT version_number FROM versions WHERE identity_label = ? "
            "ORDER BY version_number",
            (identity_a["label"],),
        ).fetchall()
        versions_b = conn.execute(
            "SELECT version_number FROM versions WHERE identity_label = ? "
            "ORDER BY version_number",
            (identity_b_key["label"],),
        ).fetchall()
        conn.close()

        assert identities == {identity_a["label"], identity_b_key["label"]}
        assert versions_a == [(1,), (2,)]
        assert versions_b == [(1,)]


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

    def test_raw_results_warning_says_version_will_not_be_retried(
        self, tmp_path, capsys
    ):
        history_dir = str(tmp_path / ".lfsr-versions")
        identity_key = compute_identity_key([1, 1, 0], 2)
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

        export_to_sqlite(db_path, history_dir, include_raw_results=True)

        captured = capsys.readouterr()
        assert "WARNING" in captured.err
        assert "this version will not be retried on future runs" in captured.err


class TestExportPartialFailure:
    def _make_history(self, base_dir, coefficients, field_order, n_versions=1):
        identity_key = compute_identity_key(coefficients, field_order)
        report = {
            "configuration": {"field_order": str(field_order), "degree": 3},
            "results_summary": {
                "field_order": str(field_order),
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

    def test_one_corrupt_identity_does_not_discard_earlier_committed_identities(
        self, tmp_path
    ):
        # Regression test for the whole-branch review's Finding 2:
        # export_to_sqlite() used to commit only once, at the very end
        # of the loop over all identities -- so a later identity's
        # corrupt version file aborted the whole export via an
        # uncaught exception, with NOTHING committed, even for earlier
        # identities that were already fully, successfully processed.
        history_dir = tmp_path / ".lfsr-versions"
        good_identity = self._make_history(str(history_dir), [1, 1, 0], 2, n_versions=1)
        bad_identity = self._make_history(
            str(history_dir), [1, 0, 1, 1], 2, n_versions=1
        )
        db_path = str(tmp_path / "export.sqlite")

        # Corrupt the bad identity's version file with invalid JSON,
        # AFTER using save_version() normally to create it.
        bad_version_path = os.path.join(
            str(history_dir), bad_identity["label"], "v1.json"
        )
        with open(bad_version_path, "w", encoding="utf-8") as f:
            f.write("{ not valid json ]")

        # list_identities() iterates a plain os.listdir(), so ordering
        # is not guaranteed alphabetical -- but the two identity labels
        # differ (different hash), and whichever processes first is
        # unaffected; what matters is the OTHER one's data survives.
        with pytest.raises(ValueError) as exc_info:
            export_to_sqlite(db_path, str(history_dir))

        assert bad_identity["label"] in str(exc_info.value)

        conn = sqlite3.connect(db_path)
        good_count = conn.execute(
            "SELECT COUNT(*) FROM versions WHERE identity_label = ?",
            (good_identity["label"],),
        ).fetchone()[0]
        bad_count = conn.execute(
            "SELECT COUNT(*) FROM versions WHERE identity_label = ?",
            (bad_identity["label"],),
        ).fetchone()[0]
        conn.close()

        assert good_count == 1  # the healthy identity's work was preserved
        assert bad_count == 0  # the corrupt identity never got committed
