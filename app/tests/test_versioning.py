import json
import os

import pytest

from lfsr.versioning import (
    add_annotation,
    compute_identity_key,
    diff_versions,
    get_history_dir,
    get_version_config,
    list_annotations,
    list_identities,
    list_versions,
    load_version,
    save_version,
)


class TestComputeIdentityKey:
    def test_same_lfsr_same_key(self):
        key_a = compute_identity_key([1, 1, 0], 2)
        key_b = compute_identity_key([1, 1, 0], 2)
        assert key_a == key_b

    def test_different_coefficients_different_key(self):
        key_a = compute_identity_key([1, 1, 0], 2)
        key_b = compute_identity_key([1, 0, 1], 2)
        assert key_a["hash"] != key_b["hash"]

    def test_different_field_order_different_key(self):
        key_a = compute_identity_key([1, 1, 0], 2)
        key_b = compute_identity_key([1, 1, 0], 3)
        assert key_a["hash"] != key_b["hash"]

    def test_label_contains_field_order_and_degree(self):
        key = compute_identity_key([1, 1, 0], 2)
        assert "gf2" in key["label"]
        assert "deg3" in key["label"]

    def test_hash_is_short_hex(self):
        key = compute_identity_key([1, 1, 0], 2)
        assert len(key["hash"]) == 8
        int(key["hash"], 16)  # raises ValueError if not valid hex

    def test_known_answer_hash_and_label(self):
        key = compute_identity_key([1, 1, 0], 2)
        assert key == {"hash": "81b1f3b4", "label": "gf2_deg3_81b1f3b4"}


def _sample_report():
    return {
        "report_type": "reproducibility_report",
        "generated": "2026-11-26T00:00:00",
        "seed": None,
        "configuration": {
            "coefficients": [1, 1, 0],
            "field_order": 2,
            "degree": 3,
        },
        "environment": {"timestamp": "2026-11-26T00:00:00"},
        "results_summary": {
            "field_order": 2,
            "lfsr_degree": 3,
            "max_period": 7,
            "is_primitive": True,
        },
        "reproducibility_instructions": {},
    }


class TestVersionStorage:
    def test_first_version_is_numbered_1(self, tmp_path):
        key = compute_identity_key([1, 1, 0], 2)
        base_dir = str(tmp_path / ".lfsr-versions")
        version_num = save_version(
            _sample_report(),
            key,
            {"algorithm": "floyd", "period_only": False, "cli_flags": []},
            base_dir=base_dir,
        )
        assert version_num == 1

    def test_second_version_is_numbered_2(self, tmp_path):
        key = compute_identity_key([1, 1, 0], 2)
        base_dir = str(tmp_path / ".lfsr-versions")
        save_version(_sample_report(), key, {"algorithm": "floyd"}, base_dir=base_dir)
        version_num = save_version(
            _sample_report(), key, {"algorithm": "brent"}, base_dir=base_dir
        )
        assert version_num == 2

    def test_different_identity_starts_at_1_independently(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        key_a = compute_identity_key([1, 1, 0], 2)
        key_b = compute_identity_key([1, 0, 1], 2)
        save_version(_sample_report(), key_a, {}, base_dir=base_dir)
        version_num_b = save_version(_sample_report(), key_b, {}, base_dir=base_dir)
        assert version_num_b == 1

    def test_saved_version_contains_metadata_and_report_fields(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        key = compute_identity_key([1, 1, 0], 2)
        save_version(
            _sample_report(),
            key,
            {"algorithm": "floyd", "period_only": True, "cli_flags": ["--period-only"]},
            base_dir=base_dir,
        )
        record = load_version(key["label"], 1, base_dir=base_dir)
        assert record["version_metadata"]["identity_key"] == key["hash"]
        assert record["version_metadata"]["version_number"] == 1
        assert record["version_metadata"]["algorithm"] == "floyd"
        assert record["version_metadata"]["period_only"] is True
        assert record["version_metadata"]["cli_flags"] == ["--period-only"]
        assert record["configuration"]["coefficients"] == [1, 1, 0]
        assert record["results_summary"]["max_period"] == 7

    def test_list_versions_returns_all_sorted(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        key = compute_identity_key([1, 1, 0], 2)
        save_version(_sample_report(), key, {"algorithm": "floyd"}, base_dir=base_dir)
        save_version(_sample_report(), key, {"algorithm": "brent"}, base_dir=base_dir)
        save_version(_sample_report(), key, {"algorithm": "auto"}, base_dir=base_dir)
        versions = list_versions(key["label"], base_dir=base_dir)
        assert len(versions) == 3
        assert [v["version_metadata"]["version_number"] for v in versions] == [1, 2, 3]
        assert [v["version_metadata"]["algorithm"] for v in versions] == [
            "floyd",
            "brent",
            "auto",
        ]

    def test_list_versions_empty_for_unknown_identity(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        assert list_versions("nonexistent_label", base_dir=base_dir) == []

    def test_load_version_raises_for_missing_version(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        key = compute_identity_key([1, 1, 0], 2)
        save_version(_sample_report(), key, {}, base_dir=base_dir)
        with pytest.raises(FileNotFoundError):
            load_version(key["label"], 99, base_dir=base_dir)

    def test_version_files_are_real_json_on_disk(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        key = compute_identity_key([1, 1, 0], 2)
        save_version(_sample_report(), key, {"algorithm": "floyd"}, base_dir=base_dir)
        history_dir = get_history_dir(key["label"], base_dir=base_dir)
        v1_path = os.path.join(history_dir, "v1.json")
        with open(v1_path) as f:
            on_disk = json.load(f)
        assert on_disk["version_metadata"]["algorithm"] == "floyd"

    def test_missing_index_does_not_overwrite_existing_version(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        key = compute_identity_key([1, 1, 0], 2)
        save_version(_sample_report(), key, {"algorithm": "floyd"}, base_dir=base_dir)

        history_dir = get_history_dir(key["label"], base_dir=base_dir)
        os.remove(os.path.join(history_dir, "index.json"))

        version_num = save_version(
            _sample_report(), key, {"algorithm": "brent"}, base_dir=base_dir
        )

        assert version_num == 2
        v1_record = load_version(key["label"], 1, base_dir=base_dir)
        assert v1_record["version_metadata"]["algorithm"] == "floyd"
        v2_record = load_version(key["label"], 2, base_dir=base_dir)
        assert v2_record["version_metadata"]["algorithm"] == "brent"

    def test_version_metadata_reserved_keys_not_overridden_by_extra(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        key = compute_identity_key([1, 1, 0], 2)
        save_version(
            _sample_report(),
            key,
            {"identity_key": "bogus", "version_number": 999, "algorithm": "floyd"},
            base_dir=base_dir,
        )
        record = load_version(key["label"], 1, base_dir=base_dir)
        assert record["version_metadata"]["identity_key"] == key["hash"]
        assert record["version_metadata"]["version_number"] == 1

    def test_list_versions_sorts_numerically_past_nine(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        key = compute_identity_key([1, 1, 0], 2)
        for i in range(11):
            save_version(
                _sample_report(), key, {"algorithm": f"run{i}"}, base_dir=base_dir
            )
        versions = list_versions(key["label"], base_dir=base_dir)
        assert [v["version_metadata"]["version_number"] for v in versions] == list(
            range(1, 12)
        )

    def test_list_versions_ignores_non_version_json_files(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        key = compute_identity_key([1, 1, 0], 2)
        save_version(_sample_report(), key, {"algorithm": "floyd"}, base_dir=base_dir)
        history_dir = get_history_dir(key["label"], base_dir=base_dir)
        with open(os.path.join(history_dir, "vnotes.json"), "w") as f:
            json.dump({"note": "not a version file"}, f)
        versions = list_versions(key["label"], base_dir=base_dir)
        assert len(versions) == 1

    def test_malformed_index_raises_clear_error(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        key = compute_identity_key([1, 1, 0], 2)
        history_dir = get_history_dir(key["label"], base_dir=base_dir)
        with open(os.path.join(history_dir, "index.json"), "w") as f:
            f.write("not valid json")
        with pytest.raises(ValueError, match="Malformed version index"):
            save_version(_sample_report(), key, {}, base_dir=base_dir)


def _record_with(
    config_overrides=None, metadata_overrides=None, results_overrides=None
):
    record = _sample_report()
    record["version_metadata"] = {
        "identity_key": "abc12345",
        "version_number": 1,
        "algorithm": "floyd",
        "period_only": False,
        "cli_flags": [],
    }
    if config_overrides:
        record["configuration"].update(config_overrides)
    if metadata_overrides:
        record["version_metadata"].update(metadata_overrides)
    if results_overrides:
        record["results_summary"].update(results_overrides)
    return record


class TestDiffVersions:
    def test_identical_records_produce_empty_diff(self):
        record = _record_with()
        diff = diff_versions(record, record)
        assert diff == {"added": {}, "changed": {}, "removed": {}}

    def test_algorithm_change_is_surfaced(self):
        record_a = _record_with(metadata_overrides={"algorithm": "floyd"})
        record_b = _record_with(metadata_overrides={"algorithm": "brent"})
        diff = diff_versions(record_a, record_b)
        assert diff["changed"]["algorithm"] == {"from": "floyd", "to": "brent"}

    def test_results_summary_change_is_surfaced(self):
        record_a = _record_with(results_overrides={"max_period": 7})
        record_b = _record_with(results_overrides={"max_period": 15})
        diff = diff_versions(record_a, record_b)
        assert diff["changed"]["max_period"] == {"from": 7, "to": 15}

    def test_configuration_change_is_surfaced(self):
        record_a = _record_with(config_overrides={"coefficients": [1, 1, 0]})
        record_b = _record_with(config_overrides={"coefficients": [1, 0, 1]})
        diff = diff_versions(record_a, record_b)
        assert diff["changed"]["coefficients"] == {
            "from": [1, 1, 0],
            "to": [1, 0, 1],
        }

    def test_identity_key_and_version_number_excluded_from_diff(self):
        record_a = _record_with(metadata_overrides={"version_number": 1})
        record_b = _record_with(metadata_overrides={"version_number": 2})
        diff = diff_versions(record_a, record_b)
        assert "version_number" not in diff["changed"]
        assert "identity_key" not in diff["changed"]

    def test_environment_and_timestamp_excluded_from_default_diff(self):
        record_a = _sample_report()
        record_a["version_metadata"] = {
            "identity_key": "x",
            "version_number": 1,
            "algorithm": "floyd",
        }
        record_a["environment"] = {"timestamp": "2026-01-01T00:00:00"}
        record_a["generated"] = "2026-01-01T00:00:00"
        record_b = dict(record_a)
        record_b["environment"] = {"timestamp": "2026-11-26T00:00:00"}
        record_b["generated"] = "2026-11-26T00:00:00"
        diff = diff_versions(record_a, record_b)
        assert diff == {"added": {}, "changed": {}, "removed": {}}

    def test_added_field_is_surfaced(self):
        record_a = _record_with()
        record_b = _record_with(results_overrides={"new_field": "value"})
        diff = diff_versions(record_a, record_b)
        assert diff["added"]["new_field"] == "value"


class TestGetVersionConfig:
    def test_json_form_contains_configuration(self):
        record = _record_with(config_overrides={"coefficients": [1, 1, 0]})
        output = get_version_config(record, as_cli=False)
        parsed = json.loads(output)
        assert parsed["coefficients"] == [1, 1, 0]

    def test_cli_form_contains_gf_order_positional(self):
        record = _record_with(config_overrides={"field_order": 2})
        output = get_version_config(record, as_cli=True)
        assert "<coeffs_csv_file>" in output
        assert " 2 " in output or output.endswith(" 2")

    def test_cli_form_includes_algorithm_flag(self):
        record = _record_with(metadata_overrides={"algorithm": "brent"})
        output = get_version_config(record, as_cli=True)
        assert "--algorithm brent" in output

    def test_cli_form_includes_period_only_flag_when_true(self):
        record = _record_with(metadata_overrides={"period_only": True})
        output = get_version_config(record, as_cli=True)
        assert "--period-only" in output

    def test_cli_form_omits_period_only_flag_when_false(self):
        record = _record_with(metadata_overrides={"period_only": False})
        output = get_version_config(record, as_cli=True)
        assert "--period-only" not in output


class TestAnnotations:
    def _make_identity_with_versions(self, tmp_path, n_versions=2):
        base_dir = str(tmp_path / ".lfsr-versions")
        identity_key = compute_identity_key([1, 1, 0], 2)
        report = {
            "configuration": {"coefficients": [1, 1, 0], "field_order": "2"},
            "results_summary": {"max_period": 7},
        }
        for _ in range(n_versions):
            save_version(
                report,
                identity_key,
                {"algorithm": "floyd", "period_only": False, "cli_flags": []},
                base_dir=base_dir,
            )
        return identity_key, base_dir

    def test_add_annotation_then_list_returns_it(self, tmp_path):
        identity_key, base_dir = self._make_identity_with_versions(tmp_path)

        add_annotation(
            identity_key["label"], 1, "first note", "Jane Doe", base_dir=base_dir
        )

        annotations = list_annotations(identity_key["label"], base_dir=base_dir)
        assert len(annotations) == 1
        assert annotations[0]["version"] == 1
        assert annotations[0]["author"] == "Jane Doe"
        assert annotations[0]["text"] == "first note"
        assert "timestamp" in annotations[0]

    def test_list_annotations_empty_history_returns_empty_list(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        result = list_annotations("gf2_deg3_nonexistent", base_dir=base_dir)
        assert result == []

    def test_multiple_annotations_on_same_version_accumulate(self, tmp_path):
        identity_key, base_dir = self._make_identity_with_versions(tmp_path)

        add_annotation(identity_key["label"], 1, "first", "Jane", base_dir=base_dir)
        add_annotation(identity_key["label"], 1, "second", "Bob", base_dir=base_dir)

        annotations = list_annotations(identity_key["label"], base_dir=base_dir)
        assert len(annotations) == 2
        assert [a["text"] for a in annotations] == ["first", "second"]

    def test_annotations_on_different_versions_both_present(self, tmp_path):
        identity_key, base_dir = self._make_identity_with_versions(
            tmp_path, n_versions=2
        )

        add_annotation(
            identity_key["label"], 2, "note on v2", "Jane", base_dir=base_dir
        )
        add_annotation(
            identity_key["label"], 1, "note on v1", "Jane", base_dir=base_dir
        )

        annotations = list_annotations(identity_key["label"], base_dir=base_dir)
        assert len(annotations) == 2
        assert [a["version"] for a in annotations] == [1, 2]  # sorted by version

    def test_add_annotation_nonexistent_version_raises(self, tmp_path):
        identity_key, base_dir = self._make_identity_with_versions(
            tmp_path, n_versions=1
        )

        with pytest.raises(FileNotFoundError):
            add_annotation(identity_key["label"], 99, "note", "Jane", base_dir=base_dir)

    def test_add_annotation_nonexistent_version_does_not_write_file(self, tmp_path):
        identity_key, base_dir = self._make_identity_with_versions(
            tmp_path, n_versions=1
        )
        history_dir = os.path.join(base_dir, identity_key["label"])
        annotations_path = os.path.join(history_dir, "annotations.json")

        with pytest.raises(FileNotFoundError):
            add_annotation(identity_key["label"], 99, "note", "Jane", base_dir=base_dir)

        assert not os.path.exists(annotations_path)

    def test_annotations_json_on_disk_shape_is_annotations_list(self, tmp_path):
        identity_key, base_dir = self._make_identity_with_versions(tmp_path)

        add_annotation(
            identity_key["label"], 1, "first note", "Jane Doe", base_dir=base_dir
        )

        history_dir = os.path.join(base_dir, identity_key["label"])
        annotations_path = os.path.join(history_dir, "annotations.json")
        with open(annotations_path, encoding="utf-8") as f:
            on_disk = json.load(f)

        assert set(on_disk.keys()) == {"annotations"}
        assert isinstance(on_disk["annotations"], list)
        assert on_disk["annotations"][0]["text"] == "first note"


class TestListIdentities:
    def test_empty_when_base_dir_does_not_exist(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        assert list_identities(base_dir=base_dir) == []

    def test_empty_when_base_dir_exists_but_has_no_subdirs(self, tmp_path):
        base_dir = tmp_path / ".lfsr-versions"
        base_dir.mkdir()
        assert list_identities(base_dir=str(base_dir)) == []

    def test_lists_identity_subdirectories(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        identity_key = compute_identity_key([1, 1, 0], 2)
        report = {
            "configuration": {"coefficients": [1, 1, 0], "field_order": "2"},
            "results_summary": {"max_period": 7},
        }
        save_version(
            report,
            identity_key,
            {"algorithm": "floyd", "period_only": False, "cli_flags": []},
            base_dir=base_dir,
        )

        identities = list_identities(base_dir=base_dir)
        assert identities == [identity_key["label"]]

    def test_lists_multiple_identities(self, tmp_path):
        base_dir = str(tmp_path / ".lfsr-versions")
        report = {
            "configuration": {"field_order": "2"},
            "results_summary": {"max_period": 7},
        }
        key_a = compute_identity_key([1, 1, 0], 2)
        key_b = compute_identity_key([1, 0, 1, 1], 2)
        save_version(
            report,
            key_a,
            {"algorithm": "floyd", "period_only": False, "cli_flags": []},
            base_dir=base_dir,
        )
        save_version(
            report,
            key_b,
            {"algorithm": "floyd", "period_only": False, "cli_flags": []},
            base_dir=base_dir,
        )

        identities = sorted(list_identities(base_dir=base_dir))
        assert identities == sorted([key_a["label"], key_b["label"]])

    def test_ignores_non_directory_entries(self, tmp_path):
        base_dir = tmp_path / ".lfsr-versions"
        base_dir.mkdir()
        (base_dir / "stray_file.txt").write_text("not an identity")
        assert list_identities(base_dir=str(base_dir)) == []
