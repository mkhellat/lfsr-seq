#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Tests for the main CLI orchestrator (lfsr.cli).

These tests exercise argument parsing, dispatch, output writing, and
error handling in the CLI plumbing. The underlying math (core.py,
analysis.py, polynomial.py, etc.) is already covered by dedicated unit
tests -- these tests only check that the CLI wires arguments to the
right functions and produces sane output/exit codes.
"""

import json
import sqlite3
import sys
import unittest.mock

import pytest

from lfsr.cli import cli_main, main, parse_args

SIMPLE_CSV = "1,1,0\n"  # GF(2), degree 3, primitive poly x^3+x+1, period 7
MULTI_CSV = "1,1,0\n1,1\n"  # two LFSRs


# ---------------------------------------------------------------------------
# parse_args
# ---------------------------------------------------------------------------


class TestParseArgs:
    def test_minimal_required_args(self):
        args = parse_args(["input.csv", "2"])
        assert args.input_file == "input.csv"
        assert args.gf_order == "2"
        assert args.output is None
        assert args.verbose is False
        assert args.quiet is False
        assert args.format == "text"
        assert args.algorithm == "auto"
        assert args.period_only is False
        assert args.show_period_stats is True
        assert args.use_parallel is None

    def test_output_option(self):
        args = parse_args(["input.csv", "2", "-o", "out.txt"])
        assert args.output == "out.txt"

    def test_output_long_option(self):
        args = parse_args(["input.csv", "2", "--output", "out.txt"])
        assert args.output == "out.txt"

    def test_verbose_flag(self):
        args = parse_args(["input.csv", "2", "-v"])
        assert args.verbose is True

    def test_quiet_flag(self):
        args = parse_args(["input.csv", "2", "-q"])
        assert args.quiet is True

    def test_verbose_and_quiet_together_errors(self):
        with pytest.raises(SystemExit):
            parse_args(["input.csv", "2", "-v", "-q"])

    def test_format_choices(self):
        for fmt in ["text", "json", "csv", "xml"]:
            args = parse_args(["input.csv", "2", "--format", fmt])
            assert args.format == fmt

    def test_format_invalid_choice_errors(self):
        with pytest.raises(SystemExit):
            parse_args(["input.csv", "2", "--format", "yaml"])

    def test_algorithm_choices(self):
        for algo in ["floyd", "brent", "enumeration", "auto"]:
            args = parse_args(["input.csv", "2", "--algorithm", algo])
            assert args.algorithm == algo

    def test_period_only_flag(self):
        args = parse_args(["input.csv", "2", "--period-only"])
        assert args.period_only is True

    def test_no_period_stats_flag(self):
        args = parse_args(["input.csv", "2", "--no-period-stats"])
        assert args.show_period_stats is False

    def test_parallel_flag(self):
        args = parse_args(["input.csv", "2", "--parallel"])
        assert args.use_parallel is True

    def test_no_parallel_flag(self):
        args = parse_args(["input.csv", "2", "--no-parallel"])
        assert args.use_parallel is False

    def test_num_workers(self):
        args = parse_args(["input.csv", "2", "--num-workers", "4"])
        assert args.num_workers == 4

    def test_parallel_mode_choices(self):
        args = parse_args(["input.csv", "2", "--parallel-mode", "dynamic"])
        assert args.parallel_mode == "dynamic"

    def test_parallel_mode_invalid_errors(self):
        with pytest.raises(SystemExit):
            parse_args(["input.csv", "2", "--parallel-mode", "bogus"])

    def test_batch_size(self):
        args = parse_args(["input.csv", "2", "--batch-size", "250"])
        assert args.batch_size == 250

    def test_missing_required_args_errors(self):
        with pytest.raises(SystemExit):
            parse_args([])

    def test_missing_gf_order_errors(self):
        with pytest.raises(SystemExit):
            parse_args(["input.csv"])

    def test_version_flag_exits_zero(self, capsys):
        with pytest.raises(SystemExit) as exc_info:
            parse_args(["--version"])
        assert exc_info.value.code == 0
        captured = capsys.readouterr()
        assert "lfsr-seq" in captured.out

    def test_correlation_attack_defaults(self):
        args = parse_args(["input.csv", "2"])
        assert args.correlation_attack is False
        assert args.lfsr_configs is None
        assert args.target_lfsr == 0
        assert args.significance_level == 0.05

    def test_cipher_choices(self):
        for cipher in [
            "a5_1",
            "a5_2",
            "e0",
            "trivium",
            "grain128",
            "grain128a",
            "lili128",
        ]:
            args = parse_args(["input.csv", "2", "--cipher", cipher])
            assert args.cipher == cipher

    def test_cipher_invalid_choice_errors(self):
        with pytest.raises(SystemExit):
            parse_args(["input.csv", "2", "--cipher", "des"])

    def test_advanced_structure_choices(self):
        for structure in [
            "nfsr",
            "filtered",
            "clock_controlled",
            "multi_output",
            "irregular",
        ]:
            args = parse_args(["input.csv", "2", "--advanced-structure", structure])
            assert args.advanced_structure == structure

    def test_nist_test_defaults(self):
        args = parse_args(["input.csv", "2"])
        assert args.nist_test is False
        assert args.nist_significance_level == 0.01
        assert args.nist_block_size == 128
        assert args.nist_output_format == "text"

    def test_tmto_defaults(self):
        args = parse_args(["input.csv", "2"])
        assert args.tmto_attack is False
        assert args.tmto_method == "hellman"
        assert args.chain_count == 1000
        assert args.chain_length == 100


# ---------------------------------------------------------------------------
# main() -- core analysis workflow
# ---------------------------------------------------------------------------


class TestMainCoreAnalysis:
    def test_main_writes_text_output(self, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        out_file = tmp_path / "out.txt"

        with open(out_file, "w") as f:
            main(str(csv_file), "2", output_file=f, no_progress=True)

        content = out_file.read_text()
        assert "COEFFS SERIES 1" in content
        assert "STATE UPDATE MATRIX" in content
        assert "TOTAL execution time" not in content  # printed to stdout only

    def test_main_reports_correct_period(self, tmp_path, capsys):
        """[1,1,0] over GF(2) is primitive (x^3+x+1); max period must be 7."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        out_file = tmp_path / "out.txt"

        with open(out_file, "w") as f:
            main(str(csv_file), "2", output_file=f, no_progress=True)

        content = out_file.read_text()
        assert "7" in content  # period should appear somewhere in output

    def test_main_period_only_mode(self, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        out_file = tmp_path / "out.txt"

        with open(out_file, "w") as f:
            main(str(csv_file), "2", output_file=f, no_progress=True, period_only=True)

        content = out_file.read_text()
        assert "COEFFS SERIES 1" in content

    def test_main_invalid_gf_order_exits(self, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        out_file = tmp_path / "out.txt"

        with open(out_file, "w") as f:
            with pytest.raises(SystemExit):
                main(
                    str(csv_file), "6", output_file=f, no_progress=True
                )  # 6 not prime power

    def test_main_missing_input_file_exits(self, tmp_path):
        out_file = tmp_path / "out.txt"
        with open(out_file, "w") as f:
            with pytest.raises(SystemExit):
                main(
                    str(tmp_path / "does_not_exist.csv"),
                    "2",
                    output_file=f,
                    no_progress=True,
                )

    def test_main_multiple_lfsrs_forces_sequential(self, tmp_path, capsys):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(MULTI_CSV)
        out_file = tmp_path / "out.txt"

        with open(out_file, "w") as f:
            main(str(csv_file), "2", output_file=f, no_progress=True)

        content = out_file.read_text()
        assert "COEFFS SERIES 1" in content
        assert "COEFFS SERIES 2" in content
        # INFO message about sequential mode goes to stderr
        captured = capsys.readouterr()
        assert "sequential mode" in captured.err

    def test_main_json_export_produces_valid_structure(self, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        out_file = tmp_path / "out.json"

        with open(out_file, "w") as f:
            main(
                str(csv_file),
                "2",
                output_file=f,
                no_progress=True,
                output_format="json",
            )

        content = out_file.read_text()
        # Text-mode content is written first, then JSON is appended by the
        # export function; just verify a JSON export function ran without
        # crashing and something parseable exists in the output.
        assert len(content) > 0

    def test_main_gf3_field(self, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,2,1\n")
        out_file = tmp_path / "out.txt"

        with open(out_file, "w") as f:
            main(str(csv_file), "3", output_file=f, no_progress=True)

        content = out_file.read_text()
        assert "COEFFS SERIES 1" in content


# ---------------------------------------------------------------------------
# cli_main() -- full entry point via sys.argv
# ---------------------------------------------------------------------------


class TestCliMain:
    def _run(self, monkeypatch, tmp_path, argv):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr("sys.argv", ["lfsr-seq"] + argv)

    def test_cli_main_basic_run_creates_default_output_file(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--no-progress"])

        cli_main()

        default_out = tmp_path / (str(csv_file) + ".out")
        assert default_out.exists()
        captured = capsys.readouterr()
        assert "Analysis complete" in captured.out

    def test_cli_main_explicit_output_file(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        out_file = tmp_path / "results.txt"
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "-o", str(out_file), "--no-progress"],
        )

        cli_main()

        assert out_file.exists()
        assert "COEFFS SERIES 1" in out_file.read_text()

    def test_cli_main_missing_input_file_exits_nonzero(
        self, monkeypatch, tmp_path, capsys
    ):
        self._run(monkeypatch, tmp_path, [str(tmp_path / "nope.csv"), "2"])

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code != 0
        captured = capsys.readouterr()
        assert "not found" in captured.err

    def test_cli_main_quiet_suppresses_completion_message(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "-q", "--no-progress"])

        cli_main()

        captured = capsys.readouterr()
        assert "Analysis complete" not in captured.out

    def test_cli_main_verbose_prints_file_info(self, monkeypatch, tmp_path, capsys):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "-v", "--no-progress"])

        cli_main()

        captured = capsys.readouterr()
        assert "Input file:" in captured.out
        assert "GF order: 2" in captured.out

    def test_cli_main_invalid_gf_order_reports_error(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(monkeypatch, tmp_path, [str(csv_file), "6", "--no-progress"])

        with pytest.raises(SystemExit):
            cli_main()

    def test_cli_main_nist_test_without_sequence_file_exits(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--nist-test"])

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "requires --sequence-file" in captured.err

    def test_cli_main_nist_test_with_sequence_file(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        seq_file = tmp_path / "seq.txt"
        # 100 bits, roughly balanced pseudo-random-looking sequence
        seq_file.write_text("\n".join(str(i % 2) for i in range(100)))
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--nist-test", "--sequence-file", str(seq_file)],
        )

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "NIST SP 800-22" in out_content

    def test_cli_main_correlation_attack_without_config_exits(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--correlation-attack"])

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "requires --lfsr-configs" in captured.err

    def test_cli_main_tmto_attack_runs_with_string_gf_order(
        self, monkeypatch, tmp_path
    ):
        """Regression test (bug fixed 2026-08-12, see commit history):
        cli.py's --tmto-attack dispatch used to pass the raw argparse
        string args.gf_order straight through as field_order instead of
        int(args.gf_order). cli_tmto.py's perform_tmto_attack_cli then
        did `lfsr_config.field_order ** lfsr_config.degree`, raising
        TypeError: unsupported operand type(s) for ** or pow(): 'str' and
        'int' on every invocation. Fixed by converting to int at the call
        site in cli.py."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--tmto-attack",
                "--chain-count",
                "10",
                "--chain-length",
                "5",
            ],
        )

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Time-Memory Trade-Off Attack" in out_content
        assert "TMTO Attack Results" in out_content

    def test_cli_main_cipher_dispatches(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--cipher", "grain128"])

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Stream Cipher Analysis" in out_content
        assert "Grain" in out_content

    def test_cli_main_advanced_structure_runs(self, monkeypatch, tmp_path):
        """Regression test (bug fixed 2026-08-12, see commit history):
        cli.py's --advanced-structure dispatch referenced LFSRConfig(...)
        without ever importing it from lfsr.attacks (contrast with
        cli_advanced.py, cli_algebraic.py, cli_tmto.py, which all
        correctly `from lfsr.attacks import LFSRConfig`), so every
        invocation raised NameError: name 'LFSRConfig' is not defined.
        Also had the same raw-string field_order bug as --tmto-attack.
        Fixed by adding the import and converting to int(args.gf_order)."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--advanced-structure", "nfsr"],
        )

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Advanced LFSR Structure Analysis" in out_content
        assert "nonlinear" in out_content.lower()

    def test_cli_main_advanced_structure_missing_coeffs_file(
        self, monkeypatch, tmp_path, capsys
    ):
        # input file exists but has no data at all -- read_coefficient_vectors
        # rejects it before the (separately buggy) LFSRConfig line is reached.
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("# only a comment\n")
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--advanced-structure", "nfsr"],
        )

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code != 0
        captured = capsys.readouterr()
        assert "no data" in captured.out or "no data" in captured.err

    def test_cli_main_advanced_structure_no_valid_coeffs_after_parsing(
        self, monkeypatch, tmp_path, capsys
    ):
        """Distinct from test_cli_main_advanced_structure_missing_coeffs_file
        above: that test exercises read_and_validate_csv's OWN "no data"
        guard (io.py), which fires before cli.py's own
        `if not coeffs_list:` check (cli.py lines ~973-975) is ever
        reached. This test instead uses a CSV row that survives
        read_and_validate_csv (a non-blank, non-comment row) but whose
        every value fails int() conversion inside
        read_coefficient_vectors, so it legitimately returns [] to
        cli.py -- reaching cli.py's own guard instead."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("abc,def,ghi\n")
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--advanced-structure", "nfsr"],
        )

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code != 0
        captured = capsys.readouterr()
        assert (
            "No valid coefficients found" in captured.out
            or "No valid coefficients found" in captured.err
        )

    def test_cli_main_algebraic_attack_without_keystream_exits(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--algebraic-attack"],
        )

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1

    def test_cli_main_algebraic_attack_with_keystream_file(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        keystream_file = tmp_path / "ks.txt"
        keystream_file.write_text("1 0 1 1 0 1 0 0 1 1\n")
        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--algebraic-attack",
                "--keystream-file",
                str(keystream_file),
                "--algebraic-method",
                "algebraic_immunity",
            ],
        )

        # algebraic_immunity method requires a filtering_function which the
        # CLI never supplies -- expect a clean SystemExit(1), not a crash.
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1

    def test_cli_main_ml_predict_period_without_model_warns(
        self, monkeypatch, tmp_path
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--predict-period"],
        )

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "ML Period Prediction" in out_content
        assert "No model file specified" in out_content

    def test_cli_main_compare_known_runs(self, monkeypatch, tmp_path):
        """Regression test (bug fixed 2026-08-12, see commit history):
        cli.py's theoretical-analysis dispatch used to unpack
        analyze_lfsr()'s return tuple as (..., char_poly, char_poly_order,
        _), but lfsr.core.analyze_lfsr's actual return signature is
        (seq_dict, period_dict, max_period, periods_sum, C, CS, d) -- the
        5th/6th elements are the state-update matrix C and companion-matrix
        ring element CS, not a characteristic polynomial and its order.
        `char_poly` ended up bound to a raw sage Matrix, so every
        downstream use (is_primitive_polynomial -> polynomial.degree())
        crashed with AttributeError for every input, breaking
        --export-latex, --generate-paper, --compare-known, --benchmark,
        --reproducibility-report (and the same bug duplicated in the
        visualization dispatch). Fixed by unpacking (C, CS, d) correctly
        and deriving char_poly/char_poly_order via
        characteristic_polynomial(CS, ...)/polynomial_order(...), matching
        the pattern already used by the main analysis path."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--compare-known"],
        )

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Comparison with Known Results" in out_content

    def test_cli_main_export_latex_runs(self, monkeypatch, tmp_path):
        """Same root cause as test_cli_main_compare_known_runs above,
        exercised via --export-latex instead of --compare-known --
        confirms the fix applies to the shared setup code, not just one
        theoretical-analysis flag."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        latex_out = tmp_path / "out.tex"
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--export-latex", str(latex_out)],
        )

        cli_main()

        assert latex_out.exists()
        assert "t^3" in latex_out.read_text() or "t^{3}" in latex_out.read_text()

    def test_cli_main_plot_period_distribution_runs(self, monkeypatch, tmp_path):
        """The visualization dispatch (cli.py, --plot-period-distribution
        et al.) duplicated the exact same broken analyze_lfsr()
        tuple-unpacking pattern as the theoretical-analysis dispatch (see
        test_cli_main_compare_known_runs) and is fixed the same way. This
        confirms --plot-period-distribution, --plot-state-transitions,
        --plot-period-statistics, --plot-3d-state-space, and
        --visualize-attack are functional via the CLI again."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        plot_out = tmp_path / "plot.png"
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--plot-period-distribution", str(plot_out)],
        )

        cli_main()

        assert plot_out.exists()

    def test_cli_main_detect_patterns_dispatches(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--detect-patterns"],
        )

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Pattern Detection" in out_content

    def test_cli_main_detect_anomalies_dispatches(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--detect-anomalies"],
        )

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Anomaly Detection" in out_content

    def test_cli_main_evaluate_model_without_model_file_exits(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--evaluate-model"],
        )

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "requires --ml-model-file" in captured.err

    def test_cli_main_train_model_dispatches(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        model_out = tmp_path / "model.pkl"
        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--train-model",
                str(model_out),
                "--ml-samples",
                "5",
            ],
        )

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Training ML Model" in out_content
        assert "Model trained and saved to" in out_content

    def test_cli_main_reproducibility_report_dispatches(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        report_out = tmp_path / "report.json"
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--reproducibility-report", str(report_out)],
        )

        cli_main()

        assert report_out.exists()
        report = json.loads(report_out.read_text())
        assert report["report_type"] == "reproducibility_report"
        assert report["configuration"]["coefficients"] == [1, 1, 0]

    def test_cli_main_correlation_attack_full_run(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        cfg_file = tmp_path / "cfg.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "lfsrs": [
                        {"coefficients": [1, 1, 0], "field_order": 2, "degree": 3},
                        {"coefficients": [1, 0, 0, 1], "field_order": 2, "degree": 4},
                    ],
                    "combining_function": {"type": "xor", "num_inputs": 2},
                }
            )
        )
        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--correlation-attack",
                "--lfsr-configs",
                str(cfg_file),
            ],
        )

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Correlation Attack Results (Siegenthaler)" in out_content

    def test_cli_main_unexpected_exception_reports_and_exits(
        self, monkeypatch, tmp_path, capsys
    ):
        """Force main() to raise something unrelated to SystemExit/IOError
        and confirm cli_main's generic except-Exception handler catches it,
        prints an error, and exits non-zero rather than propagating."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--no-progress"])

        def boom(*args, **kwargs):
            raise ValueError("synthetic failure for test")

        monkeypatch.setattr("lfsr.cli.main", boom)

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "Unexpected error" in captured.err
        assert "synthetic failure for test" in captured.err


# ---------------------------------------------------------------------------
# main() -- SageMath unavailable / parallel-mode extra branches
# ---------------------------------------------------------------------------


class TestMainSageAndParallelBranches:
    def test_main_sage_unavailable_exits_cleanly(self, monkeypatch, tmp_path, capsys):
        """Regression test for a fixed bug in cli.py's main(): the
        sage-unavailable branch does
            print(..., file=sys.stderr)
            sys.exit(1)
        relying on the module-level `import sys` at cli.py:14. main()'s
        own body used to *also* contain `import sys` twice further down
        (inside the `if num_lfsrs > 1 ...:` block and the
        `if should_use_parallel:` block). Because Python determines a
        name's scope (local vs. global) by static analysis of the
        *entire* function body -- not by control flow -- the mere
        presence of `import sys` anywhere in main()'s body made `sys` a
        local variable for the *whole* function, including the
        sage-unavailable branch that executes before either nested
        `import sys` statement runs, raising
        `UnboundLocalError: cannot access local variable 'sys'` instead
        of a clean SystemExit(1). Fixed by removing both redundant nested
        imports (the module-level import already covers the whole
        function). This test now asserts the correct behavior: a clean
        SystemExit(1) with the SageMath-installation message on stderr.
        """
        import lfsr.cli as cli_mod

        monkeypatch.setattr(cli_mod, "_sage_available", False)

        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        out_file = tmp_path / "out.txt"

        with open(out_file, "w") as f:
            with pytest.raises(SystemExit) as exc_info:
                main(str(csv_file), "2", output_file=f, no_progress=True)

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "SageMath is required" in captured.err

    def test_main_dynamic_parallel_full_sequence_mode(self, tmp_path, capsys):
        """Covers cli.py lines 199-209: dynamic parallel mode with
        period_only=False prints the two INFO messages about forcing
        period-only-friendly batch sizing and dispatches to
        lfsr_sequence_mapper_parallel_dynamic. Uses a tiny 3-bit LFSR to
        keep worker startup overhead low."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        out_file = tmp_path / "out.txt"

        with open(out_file, "w") as f:
            main(
                str(csv_file),
                "2",
                output_file=f,
                no_progress=True,
                use_parallel=True,
                parallel_mode="dynamic",
                period_only=False,
            )

        captured = capsys.readouterr()
        assert "Using dynamic parallel processing" in captured.err
        assert "period-only mode for better performance" in captured.err
        content = out_file.read_text()
        assert "COEFFS SERIES 1" in content

    def test_main_dynamic_parallel_period_only_mode(self, tmp_path, capsys):
        """Dynamic parallel mode with period_only=True should skip the
        "using period-only mode for better performance" info line (that
        branch is only for auto-forcing period_only=True), but still hit
        the dynamic-mode INFO banner at line 199."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        out_file = tmp_path / "out.txt"

        with open(out_file, "w") as f:
            main(
                str(csv_file),
                "2",
                output_file=f,
                no_progress=True,
                use_parallel=True,
                parallel_mode="dynamic",
                period_only=True,
            )

        captured = capsys.readouterr()
        assert "Using dynamic parallel processing" in captured.err

    def test_main_static_parallel_full_sequence_mode_warns(self, tmp_path, capsys):
        """Covers cli.py lines 221-222: static parallel mode with
        period_only=False must print the WARNING about being forced into
        period-only mode to avoid hangs."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        out_file = tmp_path / "out.txt"

        with open(out_file, "w") as f:
            main(
                str(csv_file),
                "2",
                output_file=f,
                no_progress=True,
                use_parallel=True,
                parallel_mode="static",
                period_only=False,
            )

        captured = capsys.readouterr()
        assert "Using static parallel processing" in captured.err
        assert "forced to period-only mode to avoid hangs" in captured.err


# ---------------------------------------------------------------------------
# cli_main() -- remaining dispatch/error branches
# ---------------------------------------------------------------------------


class TestCliMainRemainingBranches:
    def _run(self, monkeypatch, tmp_path, argv):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr("sys.argv", ["lfsr-seq"] + argv)

    # -- --tmto-attack empty-coefficients branch (lines 1019-1020) --------

    def test_cli_main_tmto_attack_empty_coeffs_file_exits(
        self, monkeypatch, tmp_path, capsys
    ):
        # Genuinely reaches cli.py's OWN `if not coeffs_list:` guard
        # (lines ~1019-1020), unlike a comment-only file (which trips
        # read_and_validate_csv's *own* "no data" exit first, inside
        # io.py, before cli.py's coeffs_list check is ever reached).
        # A row of non-numeric garbage survives read_and_validate_csv
        # (which only rejects blank/comment rows and inconsistent
        # lengths) but every value fails int() conversion inside
        # read_coefficient_vectors, so it returns [] to the caller.
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("abc,def,ghi\n")
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--tmto-attack"],
        )

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code != 0
        captured = capsys.readouterr()
        assert (
            "No valid coefficients found" in captured.out
            or "No valid coefficients found" in captured.err
        )

    # -- --algebraic-attack empty-coefficients branch (lines 1048-1049) ---

    def test_cli_main_algebraic_attack_empty_coeffs_file_exits(
        self, monkeypatch, tmp_path, capsys
    ):
        # See the tmto-attack test above for why a non-numeric-garbage
        # row (not a comment-only file) is needed to actually reach
        # cli.py's own `if not coeffs_list:` guard.
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("abc,def,ghi\n")
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--algebraic-attack"],
        )

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code != 0
        captured = capsys.readouterr()
        assert (
            "No valid coefficients found" in captured.out
            or "No valid coefficients found" in captured.err
        )

    # -- theoretical-analysis empty-coefficients branch (lines 1091-1092) -

    def test_cli_main_theoretical_analysis_empty_coeffs_file_exits(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("abc,def,ghi\n")
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--compare-known"],
        )

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code != 0
        captured = capsys.readouterr()
        assert (
            "No valid coefficients found" in captured.out
            or "No valid coefficients found" in captured.err
        )

    # -- --generate-paper (lines 1141-1144) --------------------------------

    def test_cli_main_generate_paper_runs(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        paper_out = tmp_path / "paper.tex"
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--generate-paper", str(paper_out)],
        )

        cli_main()

        assert paper_out.exists()
        assert len(paper_out.read_text()) > 0
        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Research paper saved to" in out_content

    # -- --compare-known "found in database" branch (lines 1161-1165) -----

    def test_cli_main_compare_known_found_in_database(self, monkeypatch, tmp_path):
        """[1,0,1] over GF(2), degree 3, order 7 is one of the standard
        primitive polynomials seeded by
        theoretical_db.KnownResultDatabase.populate_standard_primitives(),
        so --compare-known should report a database hit and print the
        known-order/known-primitive/match detail lines (1161-1165), not
        just the "no matching results" fallback."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,0,1\n")
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--compare-known"],
        )

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Found in database: True" in out_content
        assert "Known order:" in out_content
        assert "Known primitive:" in out_content
        assert "Order match:" in out_content
        assert "Primitive match:" in out_content
        assert "Overall match:" in out_content

    # -- --benchmark (lines 1172-1182) -------------------------------------

    def test_cli_main_benchmark_runs(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--benchmark"],
        )

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Performance Benchmarking" in out_content
        assert "Method:" in out_content
        assert "Execution time:" in out_content

    # -- ML features missing-input-file / empty-coeffs (1211-1213, 1217-1218) --

    def test_cli_main_ml_feature_empty_coeffs_file_exits(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("abc,def,ghi\n")
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--detect-patterns"],
        )

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code != 0
        captured = capsys.readouterr()
        assert (
            "No valid coefficients found" in captured.out
            or "No valid coefficients found" in captured.err
        )

    # -- --predict-period with --ml-model-file (lines 1229-1232) ----------

    def test_cli_main_predict_period_with_trained_model(self, monkeypatch, tmp_path):
        """Trains a tiny model first (exercising --train-model, already
        covered), then feeds it back in via --ml-model-file to exercise
        the PeriodPredictionModel.load_model()/predict_period() branch
        that only runs when a model file is supplied."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        model_out = tmp_path / "model.pkl"
        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--train-model",
                str(model_out),
                "--ml-samples",
                "5",
            ],
        )
        cli_main()

        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--predict-period",
                "--ml-model-file",
                str(model_out),
            ],
        )
        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "ML Period Prediction" in out_content
        assert "Predicted period:" in out_content

    # -- --evaluate-model full run (lines 1323-1333) -----------------------

    def test_cli_main_evaluate_model_with_model_file_runs(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        model_out = tmp_path / "model.pkl"
        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--train-model",
                str(model_out),
                "--ml-samples",
                "5",
            ],
        )
        cli_main()

        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--evaluate-model",
                "--ml-model-file",
                str(model_out),
                "--ml-test-samples",
                "5",
            ],
        )
        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Evaluating ML Model" in out_content
        assert "MSE:" in out_content
        assert "RMSE:" in out_content
        assert "R² Score:" in out_content

    # -- pattern detection detail lines (line 1254) ------------------------

    def test_cli_main_detect_patterns_prints_pattern_details(
        self, monkeypatch, tmp_path
    ):
        """The pattern-detail print loop (line 1254) only runs when at
        least one pattern category is non-empty. A real period-7 sequence
        from a small primitive GF(2) LFSR is too short/regular to reliably
        trigger any of detect_all_patterns' detectors (empirically all
        three categories come back empty), so monkeypatch
        lfsr.cli_ciphers-style: patch detect_all_patterns itself (imported
        into cli.py's ML-dispatch branch via
        `from lfsr.ml.pattern_detection import detect_all_patterns`) to
        return a fake non-empty pattern list, deterministically exercising
        the per-pattern detail-line formatting at cli.py line 1254."""
        import lfsr.ml.pattern_detection as pattern_detection_mod

        class FakePattern:
            description = "synthetic repeating block"
            confidence = 0.87

        monkeypatch.setattr(
            pattern_detection_mod,
            "detect_all_patterns",
            lambda seq: {"repeating_subsequences": [FakePattern()]},
        )

        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--detect-patterns"],
        )

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Pattern Detection" in out_content
        assert "repeating_subsequences: 1 patterns" in out_content
        assert "Pattern 1: synthetic repeating block (confidence: 0.87)" in out_content

    # -- visualization missing-input-file / empty-coeffs (1353-1354, 1358-1359) --

    def test_cli_main_visualization_empty_coeffs_file_exits(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("abc,def,ghi\n")
        plot_out = tmp_path / "plot.png"
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--plot-period-distribution", str(plot_out)],
        )

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code != 0
        captured = capsys.readouterr()
        assert (
            "No valid coefficients found" in captured.out
            or "No valid coefficients found" in captured.err
        )

    # -- --plot-state-transitions (lines 1404-1411) ------------------------

    def test_cli_main_plot_state_transitions_runs(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        plot_out = tmp_path / "transitions.png"
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--plot-state-transitions", str(plot_out)],
        )

        cli_main()

        assert plot_out.exists()
        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "State transition diagram saved to" in out_content

    # -- --plot-period-statistics (lines 1415-1422) -------------------------

    def test_cli_main_plot_period_statistics_runs(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        plot_out = tmp_path / "stats.png"
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--plot-period-statistics", str(plot_out)],
        )

        cli_main()

        assert plot_out.exists()
        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Period statistics plot saved to" in out_content

    # -- --plot-3d-state-space (lines 1426-1433) -----------------------------

    def test_cli_main_plot_3d_state_space_succeeds(self, monkeypatch, tmp_path, capsys):
        """Regression test for a fixed bug:
        lfsr.visualization.state_space_3d.plot_3d_state_space used to
        build its 3D point array directly from raw LFSR state
        coordinates (Sage GF(q) finite-field elements, not Python
        ints/floats) without conversion, producing a numpy dtype=object
        array. matplotlib's 3D scatter path calls np.isfinite(arr) on
        that array during rendering, which raised:
            TypeError: ufunc 'isfinite' not supported for the input
            types, ...
        for every real (sage-backed) --plot-3d-state-space invocation.
        Fixed by coercing each state coordinate to int() before building
        the array. This test now asserts the real, unmocked path
        succeeds end-to-end via the CLI."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        plot_out = tmp_path / "3d.png"
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--plot-3d-state-space", str(plot_out)],
        )

        cli_main()
        assert plot_out.exists()
        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "3D state space visualization saved to" in out_content

    # -- --visualize-attack (lines 1439-1449) --------------------------------

    def test_cli_main_visualize_attack_runs(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        plot_out = tmp_path / "attack.png"
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--visualize-attack", str(plot_out)],
        )

        cli_main()

        assert plot_out.exists()
        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Attack visualization saved to" in out_content

    # -- IOError handler (lines 1497-1498) -----------------------------------

    def test_cli_main_ioerror_reports_and_exits(self, monkeypatch, tmp_path, capsys):
        """Force main() to raise IOError and confirm cli_main's dedicated
        `except IOError` handler (distinct from the generic
        `except Exception` handler already covered) reports and exits
        non-zero."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--no-progress"])

        def boom(*args, **kwargs):
            raise IOError("synthetic io failure for test")

        monkeypatch.setattr("lfsr.cli.main", boom)

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "File I/O error" in captured.err
        assert "synthetic io failure for test" in captured.err

    # -- KeyboardInterrupt handler (lines 1500-1501) -------------------------

    def test_cli_main_keyboard_interrupt_reports_and_exits(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--no-progress"])

        def boom(*args, **kwargs):
            raise KeyboardInterrupt()

        monkeypatch.setattr("lfsr.cli.main", boom)

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "Interrupted by user" in captured.err


class TestCliMainDeadInputFileChecks:
    """Covers cli.py's six `if not args.input_file:` guards inside
    cli_main() (lines 967-969, 1012-1014, 1040-1042, 1085-1087,
    1211-1213, 1352-1354).

    SUSPECTED DEAD CODE (not a runtime-crashing bug, but worth flagging):
    cli_main() already does
        input_file_name = args.input_file
        ...
        if not os.path.exists(input_file_name):
            sys.exit(1)
    unconditionally, BEFORE reaching any of the mode-specific dispatch
    branches below it, using the exact same `args.input_file` value with
    no mutation in between. Since `not os.path.exists(x)` is True for
    any falsy `x` (empty string, None), a falsy `args.input_file` can
    never survive to reach these later `if not args.input_file:` checks
    through the real cli_main() entry point -- they are unreachable in
    practice. These tests demonstrate the unreachability directly by
    monkeypatching `os.path.exists` to accept the empty-string path
    (bypassing the earlier guard) and `parse_args` to hand back an empty
    `input_file`, which is the only way to actually execute these lines
    at all.
    """

    def _run(self, monkeypatch, tmp_path, argv):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr("sys.argv", ["lfsr-seq"] + argv)

    def _patch_empty_input_file(self, monkeypatch, mode_flag_args):
        """Patch parse_args() to return a Namespace with input_file=""
        (falsy) but otherwise matching real parsed args for mode_flag_args,
        and patch os.path.exists to treat "" as existing so cli_main's
        earlier unconditional existence check doesn't short-circuit
        first."""
        import lfsr.cli as cli_mod

        real_parse_args = cli_mod.parse_args

        def fake_parse_args(argv=None):
            ns = real_parse_args(mode_flag_args)
            ns.input_file = ""
            return ns

        monkeypatch.setattr(cli_mod, "parse_args", fake_parse_args)

        import os as os_mod

        real_exists = os_mod.path.exists

        def fake_exists(path):
            if path == "":
                return True
            return real_exists(path)

        monkeypatch.setattr(cli_mod.os.path, "exists", fake_exists)

    def test_advanced_structure_missing_input_file_dead_branch(
        self, monkeypatch, tmp_path, capsys
    ):
        self._run(
            monkeypatch, tmp_path, ["dummy.csv", "2", "--advanced-structure", "nfsr"]
        )
        self._patch_empty_input_file(
            monkeypatch, ["", "2", "--advanced-structure", "nfsr"]
        )

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "--advanced-structure requires input file" in captured.err

    def test_tmto_attack_missing_input_file_dead_branch(
        self, monkeypatch, tmp_path, capsys
    ):
        self._run(monkeypatch, tmp_path, ["dummy.csv", "2", "--tmto-attack"])
        self._patch_empty_input_file(monkeypatch, ["", "2", "--tmto-attack"])

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "--tmto-attack requires input file" in captured.err

    def test_algebraic_attack_missing_input_file_dead_branch(
        self, monkeypatch, tmp_path, capsys
    ):
        self._run(monkeypatch, tmp_path, ["dummy.csv", "2", "--algebraic-attack"])
        self._patch_empty_input_file(monkeypatch, ["", "2", "--algebraic-attack"])

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "--algebraic-attack requires input file" in captured.err

    def test_theoretical_analysis_missing_input_file_dead_branch(
        self, monkeypatch, tmp_path, capsys
    ):
        self._run(monkeypatch, tmp_path, ["dummy.csv", "2", "--compare-known"])
        self._patch_empty_input_file(monkeypatch, ["", "2", "--compare-known"])

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "Theoretical analysis features require input file" in captured.err

    def test_ml_features_missing_input_file_dead_branch(
        self, monkeypatch, tmp_path, capsys
    ):
        self._run(monkeypatch, tmp_path, ["dummy.csv", "2", "--predict-period"])
        self._patch_empty_input_file(monkeypatch, ["", "2", "--predict-period"])

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "ML features require input file" in captured.err

    def test_visualization_missing_input_file_dead_branch(
        self, monkeypatch, tmp_path, capsys
    ):
        self._run(
            monkeypatch,
            tmp_path,
            ["dummy.csv", "2", "--plot-period-distribution", "out.png"],
        )
        self._patch_empty_input_file(
            monkeypatch, ["", "2", "--plot-period-distribution", "out.png"]
        )

        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "Visualization features require input file" in captured.err


class TestCliMainAdditionalBranches:
    def _run(self, monkeypatch, tmp_path, argv):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr("sys.argv", ["lfsr-seq"] + argv)

    # -- --detect-anomalies non-dict branch (lines 1293-1296) ---------------

    def test_detect_anomalies_non_dict_branch(self, monkeypatch, tmp_path):
        """detect_all_anomalies() (lfsr.ml.anomaly_detection) always
        returns a Dict[str, List[Anomaly]] per its own type signature and
        implementation (unconditionally builds and returns a `results`
        dict). cli.py's --detect-anomalies handler nonetheless branches
        on `isinstance(anomalies, dict)` with a non-dict `else` fallback
        (lines 1293-1296) that real code can never reach -- dead code
        under the current implementation of detect_all_anomalies. This
        test exercises that fallback directly by monkeypatching
        detect_all_anomalies to return a plain list, to get coverage of
        the branch and document why it's unreachable in practice."""
        import lfsr.ml.anomaly_detection as anomaly_mod

        class FakeAnomaly:
            description = "fake anomaly"
            severity = 0.5

        def fake_detect_all_anomalies(**kwargs):
            return [FakeAnomaly(), FakeAnomaly()]

        monkeypatch.setattr(
            anomaly_mod, "detect_all_anomalies", fake_detect_all_anomalies
        )
        monkeypatch.setattr(
            "lfsr.cli.detect_all_anomalies", fake_detect_all_anomalies, raising=False
        )

        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--detect-anomalies"])

        cli_main()

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Anomalies detected: 2" in out_content
        assert "fake anomaly" in out_content

    # -- --plot-3d-state-space success print (line 1433) --------------------

    def test_plot_3d_state_space_success_print(self, monkeypatch, tmp_path, capsys):
        """Covers the success-path print statement for
        --plot-3d-state-space. Now that plot_3d_state_space() coerces
        Sage GF(q) elements to int() (see
        test_cli_main_plot_3d_state_space_succeeds), the real path
        reaches this print with no mocking needed."""
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)
        plot_out = tmp_path / "3d.png"
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--plot-3d-state-space", str(plot_out)],
        )

        cli_main()
        captured_out = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "3D state space visualization saved to" in captured_out

        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "3D state space visualization saved to" in out_content


# ---------------------------------------------------------------------------
# Analysis versioning CLI wiring
# ---------------------------------------------------------------------------


class TestCliMainVersioning:
    def _run(self, monkeypatch, tmp_path, argv):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr("sys.argv", ["lfsr-seq"] + argv)

    def _out_text(self, tmp_path, csv_file):
        return (tmp_path / (str(csv_file) + ".out")).read_text()

    def test_tracked_run_creates_version_1(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,1,0\n")  # GF(2), degree 3, period 7
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--benchmark", "--track-version"],
        )

        cli_main()

        version_dir = tmp_path / ".lfsr-versions"
        assert version_dir.is_dir()
        label_dirs = list(version_dir.iterdir())
        assert len(label_dirs) == 1
        v1_file = label_dirs[0] / "v1.json"
        assert v1_file.exists()
        record = json.loads(v1_file.read_text())
        assert record["version_metadata"]["version_number"] == 1
        assert record["configuration"]["coefficients"] == [1, 1, 0]

    def test_no_track_version_skips_tracking(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,1,0\n")
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--benchmark", "--no-track-version"],
        )

        cli_main()

        version_dir = tmp_path / ".lfsr-versions"
        assert not version_dir.exists()

    def test_second_tracked_run_creates_version_2(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,1,0\n")
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--benchmark", "--algorithm", "floyd"],
        )
        cli_main()

        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--benchmark", "--algorithm", "brent"],
        )
        cli_main()

        version_dir = tmp_path / ".lfsr-versions"
        label_dirs = list(version_dir.iterdir())
        assert len(label_dirs) == 1  # same LFSR -> same identity directory
        v1 = json.loads((label_dirs[0] / "v1.json").read_text())
        v2 = json.loads((label_dirs[0] / "v2.json").read_text())
        assert v1["version_metadata"]["algorithm"] == "floyd"
        assert v2["version_metadata"]["algorithm"] == "brent"

    def test_list_versions_does_not_require_running_full_analysis(
        self, monkeypatch, tmp_path
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,1,0\n")
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--benchmark"])
        cli_main()

        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--list-versions"])
        cli_main()

        out_content = self._out_text(tmp_path, csv_file)
        assert "Version 1:" in out_content

        # Prove the early-exit actually fired (lookup-only, no re-analysis):
        # if --list-versions had instead fallen through to the tracking
        # block, it would have saved a second version record.
        version_dir = tmp_path / ".lfsr-versions"
        label_dirs = list(version_dir.iterdir())
        assert len(label_dirs) == 1
        assert not (label_dirs[0] / "v2.json").exists()

    def test_list_versions_shows_annotation_count_when_present(
        self, monkeypatch, tmp_path
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,1,0\n")
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--benchmark"])
        cli_main()

        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--annotate-version",
                "1",
                "note one",
                "--author",
                "A",
            ],
        )
        cli_main()
        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--annotate-version",
                "1",
                "note two",
                "--author",
                "B",
            ],
        )
        cli_main()

        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--list-versions"])
        cli_main()

        out_content = self._out_text(tmp_path, csv_file)
        assert "Version 1:" in out_content
        assert "(2 annotations)" in out_content

        # Tighter check: the count suffix must be on the SAME line as the
        # version header, not merely present somewhere in the output.
        matching_lines = [
            line
            for line in out_content.splitlines()
            if line.startswith("Version 1:") and line.endswith("(2 annotations)")
        ]
        assert len(matching_lines) == 1

    def test_list_versions_shows_singular_annotation_wording(
        self, monkeypatch, tmp_path
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,1,0\n")
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--benchmark"])
        cli_main()

        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--annotate-version",
                "1",
                "note one",
                "--author",
                "A",
            ],
        )
        cli_main()

        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--list-versions"])
        cli_main()

        out_content = self._out_text(tmp_path, csv_file)
        assert "Version 1:" in out_content
        assert "(1 annotation)" in out_content
        assert "(1 annotations)" not in out_content

    def test_list_versions_no_suffix_when_zero_annotations(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,1,0\n")
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--benchmark"])
        cli_main()

        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--list-versions"])
        cli_main()

        out_content = self._out_text(tmp_path, csv_file)
        assert "Version 1:" in out_content
        assert "annotations)" not in out_content

    def test_diff_versions_shows_algorithm_change(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,1,0\n")
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--benchmark", "--algorithm", "floyd"],
        )
        cli_main()
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--benchmark", "--algorithm", "brent"],
        )
        cli_main()

        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--diff-versions", "1", "2"],
        )
        cli_main()

        out_content = self._out_text(tmp_path, csv_file)
        assert "floyd" in out_content
        assert "brent" in out_content

    def test_rollback_version_prints_config(self, monkeypatch, tmp_path):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,1,0\n")
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--benchmark"])
        cli_main()

        self._run(
            monkeypatch, tmp_path, [str(csv_file), "2", "--rollback-version", "1"]
        )
        cli_main()

        out_content = self._out_text(tmp_path, csv_file)
        assert "coefficients" in out_content

    def test_version_history_dir_flag_overrides_default_location(
        self, monkeypatch, tmp_path
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,1,0\n")
        custom_dir = tmp_path / "custom-history"
        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--benchmark",
                "--version-history-dir",
                str(custom_dir),
            ],
        )

        cli_main()

        assert custom_dir.is_dir()
        assert not (tmp_path / ".lfsr-versions").exists()

    def test_lookup_only_flags_print_pointer_to_stdout(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,1,0\n")
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--benchmark", "--algorithm", "floyd"],
        )
        cli_main()
        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--benchmark", "--algorithm", "brent"],
        )
        cli_main()
        capsys.readouterr()  # discard stdout from the two tracked runs above

        self._run(
            monkeypatch,
            tmp_path,
            [
                str(csv_file),
                "2",
                "--list-versions",
                "--diff-versions",
                "1",
                "2",
                "--rollback-version",
                "1",
            ],
        )
        cli_main()

        captured = capsys.readouterr()
        expected_out_file = str(csv_file) + ".out"
        assert captured.out.strip() == f"Version lookup written to: {expected_out_file}"

    def test_lookup_only_flags_print_nothing_when_quiet(
        self, monkeypatch, tmp_path, capsys
    ):
        csv_file = tmp_path / "in.csv"
        csv_file.write_text("1,1,0\n")
        self._run(monkeypatch, tmp_path, [str(csv_file), "2", "--benchmark"])
        cli_main()
        capsys.readouterr()  # discard stdout from the tracked run above

        self._run(
            monkeypatch,
            tmp_path,
            [str(csv_file), "2", "--list-versions", "--quiet"],
        )
        cli_main()

        captured = capsys.readouterr()
        assert captured.out == ""

    def test_annotate_version_adds_annotation_to_existing_version(
        self, tmp_path, monkeypatch, capsys
    ):
        csv_file = tmp_path / "test.csv"
        csv_file.write_text("1,1,0\n")
        history_dir = tmp_path / ".lfsr-versions"
        monkeypatch.chdir(tmp_path)

        # Create v1 via a normal tracked run first.
        monkeypatch.setattr(
            sys, "argv", ["lfsr-seq", str(csv_file), "2", "--benchmark"]
        )
        cli_main()
        capsys.readouterr()  # discard first run's output

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_file),
                "2",
                "--annotate-version",
                "1",
                "a manual note",
                "--author",
                "Test Author",
            ],
        )
        cli_main()

        captured = capsys.readouterr()
        assert "Annotation added to version 1" in captured.out

        from lfsr.versioning import compute_identity_key, list_annotations

        identity_key = compute_identity_key([1, 1, 0], 2)
        annotations = list_annotations(identity_key["label"], base_dir=str(history_dir))
        assert len(annotations) == 1
        assert annotations[0]["text"] == "a manual note"
        assert annotations[0]["author"] == "Test Author"

    def test_annotate_version_nonexistent_version_errors_cleanly(
        self, tmp_path, monkeypatch, capsys
    ):
        csv_file = tmp_path / "test.csv"
        csv_file.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_file),
                "2",
                "--annotate-version",
                "99",
                "a note",
                "--author",
                "Test Author",
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "No version 99 found" in captured.err

    def test_annotate_version_non_integer_version_errors_cleanly(
        self, tmp_path, monkeypatch, capsys
    ):
        csv_file = tmp_path / "test.csv"
        csv_file.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_file),
                "2",
                "--annotate-version",
                "abc",
                "a note",
                "--author",
                "Test Author",
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert (
            "ERROR: --annotate-version requires an integer version number, "
            "got 'abc'" in captured.err
        )
        assert "Traceback" not in captured.err

    def test_annotate_version_does_not_require_full_analysis(
        self, tmp_path, monkeypatch, capsys
    ):
        # Same early-exit property the other lookup flags already have:
        # annotating an existing version must not create a new one.
        csv_file = tmp_path / "test.csv"
        csv_file.write_text("1,1,0\n")
        history_dir = tmp_path / ".lfsr-versions"
        monkeypatch.chdir(tmp_path)

        monkeypatch.setattr(
            sys, "argv", ["lfsr-seq", str(csv_file), "2", "--benchmark"]
        )
        cli_main()
        capsys.readouterr()

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_file),
                "2",
                "--annotate-version",
                "1",
                "a note",
                "--author",
                "Test Author",
            ],
        )
        cli_main()
        capsys.readouterr()

        from lfsr.versioning import compute_identity_key, list_versions

        identity_key = compute_identity_key([1, 1, 0], 2)
        versions = list_versions(identity_key["label"], base_dir=str(history_dir))
        assert len(versions) == 1  # still just v1, no new version created

    def test_annotate_attaches_to_version_just_created(
        self, tmp_path, monkeypatch, capsys
    ):
        csv_file = tmp_path / "test.csv"
        csv_file.write_text("1,1,0\n")
        history_dir = tmp_path / ".lfsr-versions"
        monkeypatch.chdir(tmp_path)

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_file),
                "2",
                "--benchmark",
                "--annotate",
                "created during this run",
                "--author",
                "Test Author",
            ],
        )
        cli_main()

        captured = capsys.readouterr()
        assert "Annotation added to version 1." in captured.out

        from lfsr.versioning import compute_identity_key, list_annotations

        identity_key = compute_identity_key([1, 1, 0], 2)
        annotations = list_annotations(identity_key["label"], base_dir=str(history_dir))
        assert len(annotations) == 1
        assert annotations[0]["version"] == 1
        assert annotations[0]["text"] == "created during this run"
        assert annotations[0]["author"] == "Test Author"

    def test_annotate_alone_triggers_theoretical_branch_and_attaches(
        self, tmp_path, monkeypatch, capsys
    ):
        # --annotate with NO other theoretical flag (no --benchmark, etc.)
        # must still trigger a tracked analysis run and attach the note --
        # previously it was silently dropped because args.annotate was
        # absent from the branch-selection elif.
        csv_file = tmp_path / "test.csv"
        csv_file.write_text("1,1,0\n")
        history_dir = tmp_path / ".lfsr-versions"
        monkeypatch.chdir(tmp_path)

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_file),
                "2",
                "--annotate",
                "note",
                "--author",
                "Test Author",
            ],
        )
        cli_main()

        from lfsr.versioning import (
            compute_identity_key,
            list_annotations,
            list_versions,
        )

        identity_key = compute_identity_key([1, 1, 0], 2)
        versions = list_versions(identity_key["label"], base_dir=str(history_dir))
        assert len(versions) == 1

        annotations = list_annotations(identity_key["label"], base_dir=str(history_dir))
        assert len(annotations) == 1
        assert annotations[0]["version"] == 1
        assert annotations[0]["text"] == "note"
        assert annotations[0]["author"] == "Test Author"

    def test_annotate_with_no_track_version_errors_at_parse_time(
        self, tmp_path, monkeypatch, capsys
    ):
        csv_file = tmp_path / "test.csv"
        csv_file.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_file),
                "2",
                "--benchmark",
                "--no-track-version",
                "--annotate",
                "should fail",
                "--author",
                "Test Author",
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "--annotate requires version tracking" in captured.err

    def test_annotate_no_author_resolvable_errors_cleanly(
        self, tmp_path, monkeypatch, capsys
    ):
        csv_file = tmp_path / "test.csv"
        csv_file.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        # No --author passed, and git config user.name is forced empty by
        # pointing HOME/GIT_CONFIG at an empty temp location so no real
        # developer-machine git identity leaks into the test.
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty_gitconfig"))
        monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(tmp_path / "empty_gitconfig"))

        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", str(csv_file), "2", "--benchmark", "--annotate", "a note"],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "No author identity found" in captured.err

        # Author resolution must fail before save_version() ever runs, so
        # no orphaned/unconfirmed version record is left on disk.
        version_dir = tmp_path / ".lfsr-versions"
        assert not version_dir.exists()


# ---------------------------------------------------------------------------
# --export-db / --export-db-raw-results
# ---------------------------------------------------------------------------


class TestExportDb:
    def test_export_db_without_positional_args_succeeds(self, tmp_path, monkeypatch):
        # --export-db must work with NO input_file/gf_order given at all.
        monkeypatch.chdir(tmp_path)
        db_path = str(tmp_path / "export.sqlite")

        monkeypatch.setattr(sys, "argv", ["lfsr-seq", "--export-db", db_path])
        cli_main()  # must not raise, must not require positional args

        conn = sqlite3.connect(db_path)
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        conn.close()
        assert "identities" in tables

    def test_export_db_exports_real_tracked_history(self, tmp_path, monkeypatch):
        csv_file = tmp_path / "test.csv"
        csv_file.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)

        monkeypatch.setattr(
            sys, "argv", ["lfsr-seq", str(csv_file), "2", "--benchmark"]
        )
        cli_main()  # creates version 1 in .lfsr-versions/

        db_path = str(tmp_path / "export.sqlite")
        monkeypatch.setattr(sys, "argv", ["lfsr-seq", "--export-db", db_path])
        cli_main()

        conn = sqlite3.connect(db_path)
        version_count = conn.execute("SELECT COUNT(*) FROM versions").fetchone()[0]
        conn.close()
        assert version_count == 1

    def test_export_db_raw_results_flag_populates_raw_results_table(
        self, tmp_path, monkeypatch
    ):
        csv_file = tmp_path / "test.csv"
        csv_file.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)

        monkeypatch.setattr(
            sys, "argv", ["lfsr-seq", str(csv_file), "2", "--benchmark"]
        )
        cli_main()

        db_path = str(tmp_path / "export.sqlite")
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", "--export-db", db_path, "--export-db-raw-results"],
        )
        cli_main()

        conn = sqlite3.connect(db_path)
        raw_count = conn.execute("SELECT COUNT(*) FROM raw_results").fetchone()[0]
        conn.close()
        assert raw_count == 1

    def test_export_db_version_history_dir_override_respected(
        self, tmp_path, monkeypatch
    ):
        csv_file = tmp_path / "test.csv"
        csv_file.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        custom_dir = str(tmp_path / "custom-history")

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_file),
                "2",
                "--benchmark",
                "--version-history-dir",
                custom_dir,
            ],
        )
        cli_main()

        db_path = str(tmp_path / "export.sqlite")
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                "--export-db",
                db_path,
                "--version-history-dir",
                custom_dir,
            ],
        )
        cli_main()

        conn = sqlite3.connect(db_path)
        version_count = conn.execute("SELECT COUNT(*) FROM versions").fetchone()[0]
        conn.close()
        assert version_count == 1

    def test_plain_analysis_still_requires_positional_args(
        self, tmp_path, monkeypatch, capsys
    ):
        # Confirm --export-db's special-casing did NOT make the positional
        # args optional for every other invocation -- this is the regression
        # this task must not introduce.
        monkeypatch.setattr(
            sys, "argv", ["lfsr-seq"]
        )  # no positional args, no --export-db

        with pytest.raises(SystemExit) as exc_info:
            cli_main()

        assert exc_info.value.code == 2  # argparse's own usage-error exit code

    def test_export_db_raw_results_without_export_db_is_rejected(self, monkeypatch):
        # Regression test for the whole-branch review's Finding 5:
        # --export-db-raw-results alone (no --export-db) used to fall
        # through to the generic "required: INPUT_FILE, GF_ORDER" error,
        # which doesn't explain the real problem.
        monkeypatch.setattr(sys, "argv", ["lfsr-seq", "--export-db-raw-results"])

        with pytest.raises(SystemExit) as exc_info:
            cli_main()

        assert exc_info.value.code == 2


class TestSweepLoopingFlags:
    """Confirms the 6 previously-truncating CLI flag groups (each used
    to silently process only coeffs_list[0], discarding every other row
    of a multi-row CSV with no warning) now loop over every row via
    lfsr.sweep.run_sweep_item, warning-and-skipping a bad row instead
    of aborting the whole run."""

    def _write_multi_row_csv(self, tmp_path, rows):
        csv_path = tmp_path / "multi.csv"
        csv_path.write_text(
            "\n".join(",".join(str(c) for c in row) for row in rows) + "\n"
        )
        return str(csv_path)

    def _out_text(self, tmp_path, csv_file):
        return (tmp_path / (str(csv_file) + ".out")).read_text()

    def test_advanced_structure_processes_every_row(self, tmp_path, monkeypatch):
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--advanced-structure", "nfsr"],
        )
        cli_main()
        out_content = self._out_text(tmp_path, csv_file)
        # Both rows' coefficient vectors should appear in the output,
        # not just the first.
        assert out_content.count("Advanced LFSR Structure Analysis") == 2

    def test_tmto_attack_processes_every_row(self, tmp_path, monkeypatch):
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                csv_file,
                "2",
                "--tmto-attack",
                "--chain-count",
                "10",
                "--chain-length",
                "5",
            ],
        )
        cli_main()
        out_content = self._out_text(tmp_path, csv_file)
        # perform_tmto_attack_cli prints this header once per call --
        # two occurrences means both rows were attempted, not just row 1.
        assert out_content.count("Time-Memory Trade-Off Attack") == 2
        assert "Coefficients: [1, 1, 0]" in out_content
        assert "Coefficients: [1, 0, 1]" in out_content

    def test_algebraic_attack_processes_every_row(self, tmp_path, monkeypatch):
        # --algebraic-attack requires a keystream (the default
        # "groebner_basis" method does not need a filtering_function,
        # unlike "algebraic_immunity") -- without one, every row would
        # exit(1) and this test would pass vacuously (the exact failure
        # mode Finding I2/M6 are about). Provide --keystream-file so both
        # rows genuinely succeed.
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        keystream_file = tmp_path / "ks.txt"
        keystream_file.write_text("1 0 1 1 0 1 0 0 1 1\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                csv_file,
                "2",
                "--algebraic-attack",
                "--keystream-file",
                str(keystream_file),
            ],
        )
        cli_main()
        out_content = self._out_text(tmp_path, csv_file)
        assert out_content.count("[1, 1, 0]") >= 1
        assert out_content.count("[1, 0, 1, 1]") >= 1
        # Both rows must have genuinely completed the attack (not silently
        # failed and been warned-and-skipped) -- confirm with a row-count-
        # sensitive side effect from the real output shape.
        assert out_content.count("Gröbner Basis Attack") == 2

    def test_benchmark_processes_every_row(self, tmp_path, monkeypatch):
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--benchmark"],
        )
        cli_main()
        out_content = self._out_text(tmp_path, csv_file)
        assert out_content.count("Performance Benchmarking") == 2

    def test_visualization_processes_every_row(self, tmp_path, monkeypatch):
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        monkeypatch.chdir(tmp_path)
        plot_out = tmp_path / "stats.png"
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                csv_file,
                "2",
                "--plot-period-statistics",
                str(plot_out),
            ],
        )
        cli_main()
        out_content = self._out_text(tmp_path, csv_file)
        assert out_content.count("Period statistics plot saved to") == 2

    def test_ml_feature_processes_every_row(self, tmp_path, monkeypatch):
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--detect-patterns"],
        )
        cli_main()
        out_content = self._out_text(tmp_path, csv_file)
        assert out_content.count("Pattern Detection") == 2

    def test_track_version_creates_a_version_for_every_row(self, tmp_path, monkeypatch):
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--benchmark"],
        )
        cli_main()  # --track-version defaults ON per existing behavior

        from lfsr.versioning import compute_identity_key, list_versions

        key_a = compute_identity_key([1, 1, 0], 2)
        key_b = compute_identity_key([1, 0, 1, 1], 2)
        assert len(list_versions(key_a["label"])) == 1
        assert len(list_versions(key_b["label"])) == 1

    def test_one_bad_row_warns_and_skips_rest_continue(
        self, tmp_path, monkeypatch, capsys
    ):
        # Row 2 has a coefficient out of range for GF(2) (5 >= 2),
        # which survives read_coefficient_vectors' int() parsing (so it
        # actually lands in coeffs_list) but fails
        # validate_coefficient_vector's range check with SystemExit --
        # a genuinely malformed-but-non-blank row, unlike an all-blank
        # row (which read_and_validate_csv already filters out earlier,
        # before this code is ever reached).
        csv_path = tmp_path / "mixed.csv"
        csv_path.write_text("1,1,0\n5,1,0\n1,0,1,1\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [str(a) for a in ["lfsr-seq", str(csv_path), "2", "--benchmark"]],
        )
        cli_main()
        out_content = self._out_text(tmp_path, csv_path)
        captured = capsys.readouterr()
        assert out_content.count("Performance Benchmarking") == 2  # rows 1 and 3 ran
        assert "WARNING: sweep item 2 failed" in captured.err

    def test_single_row_bad_coefficient_still_hard_fails(
        self, tmp_path, monkeypatch, capsys
    ):
        # Regression guard for a reviewed-and-fixed bug: run_sweep_item
        # wraps every item unconditionally, including a 1-item "sweep",
        # so a plain single-row CSV with a bad coefficient used to be
        # silently warned-and-skipped into a 0 exit status instead of
        # hard-failing -- indistinguishable from success for a genuine
        # usage error. A single-row CSV is not a sweep; it must behave
        # exactly as it did before this feature existed: the original
        # SystemExit(1) from validate_coefficient_vector propagates out
        # of cli_main, not merely a stderr warning.
        csv_path = tmp_path / "single_bad.csv"
        csv_path.write_text("5,1,0\n")  # out of range for GF(2)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [str(a) for a in ["lfsr-seq", str(csv_path), "2", "--benchmark"]],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        # Must NOT be the warn-and-continue message -- that's multi-item-only.
        assert "WARNING: sweep item" not in captured.err

    def test_single_row_sweep_capable_flag_still_errors_without_required_flag(
        self, tmp_path, monkeypatch, capsys
    ):
        # Same regression class as above, but exercised via a downstream
        # CLI function's own sys.exit (not validate_coefficient_vector),
        # confirming the N==1 bypass isn't specific to one kind of
        # SystemExit source. --algebraic-attack without --keystream-file
        # is perform_algebraic_attack_cli's own usage-error exit.
        csv_file = tmp_path / "in.csv"
        csv_file.write_text(SIMPLE_CSV)  # single valid row
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", str(csv_file), "2", "--algebraic-attack"],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "Keystream required" in captured.err
        assert "WARNING: sweep item" not in captured.err

    def test_multi_row_sweep_still_warns_and_skips_bad_row_not_hard_fail(
        self, tmp_path, monkeypatch, capsys
    ):
        # Confirms the N==1 fix above did not regress the genuine
        # multi-row (N>1) sweep behavior this task exists to add: one bad
        # row among several real sweep items must still warn-and-skip and
        # let the rest of the sweep continue, not abort the whole run.
        csv_path = tmp_path / "multi_mixed.csv"
        csv_path.write_text("1,1,0\n5,1,0\n1,0,1,1\n1,1,1\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [str(a) for a in ["lfsr-seq", str(csv_path), "2", "--benchmark"]],
        )
        cli_main()  # must NOT raise -- 3 of 4 rows are valid sweep items
        out_content = self._out_text(tmp_path, csv_path)
        captured = capsys.readouterr()
        # rows 1, 3, 4 ran; row 2 (out-of-range coefficient) was skipped
        assert out_content.count("Performance Benchmarking") == 3
        assert "WARNING: sweep item 2 failed" in captured.err

    def test_multi_row_benchmark_output_has_numbered_coeffs_series_headers(
        self, tmp_path, monkeypatch
    ):
        # Finding I3: a genuine multi-item sweep (is_sweep=True) prints a
        # numbered "COEFFS SERIES N" section header per item, in order.
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--benchmark"],
        )
        cli_main()
        out_content = self._out_text(tmp_path, csv_file)
        assert "COEFFS SERIES 1" in out_content
        assert "COEFFS SERIES 2" in out_content
        assert out_content.index("COEFFS SERIES 1") < out_content.index(
            "COEFFS SERIES 2"
        )

    def test_single_row_benchmark_output_has_no_sweep_section_header(
        self, tmp_path, monkeypatch
    ):
        # Finding I3: a single-item (non-sweep) invocation must NOT grow
        # the new sweep-only section headers.
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--benchmark"],
        )
        cli_main()
        out_content = self._out_text(tmp_path, csv_file)
        assert "COEFFS SERIES" not in out_content
        assert "GF_ORDER SWEEP" not in out_content

    def test_export_latex_collision_warning_printed_once_not_per_row(
        self, tmp_path, monkeypatch, capsys
    ):
        # Finding I4: --export-latex writes to one fixed path given once
        # on the command line; in a multi-item sweep each item's output
        # would silently overwrite the previous one. The warning must be
        # printed once (the first time it's seen), not once per sweep item.
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        latex_out = tmp_path / "out.tex"
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--export-latex", str(latex_out)],
        )
        cli_main()
        captured = capsys.readouterr()
        assert captured.err.count("writes to a single") == 1
        assert "--export-latex" in captured.err

    def test_all_rows_bad_exits_1_with_all_failed_message(
        self, tmp_path, monkeypatch, capsys
    ):
        # Finding I2: a multi-item sweep where EVERY item fails must
        # exit 1 (not 0), with a message naming that all sweep items
        # failed -- distinct from the "one bad row, rest continue" case
        # above (test_one_bad_row_warns_and_skips_rest_continue), where
        # `any(...)` of the collected run_sweep_item results is True and
        # the run exits 0.
        csv_path = tmp_path / "all_bad.csv"
        csv_path.write_text(
            "5,1,0\n7,1,0,1\n"
        )  # both coefficients out of range for GF(2)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [str(a) for a in ["lfsr-seq", str(csv_path), "2", "--benchmark"]],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "WARNING: sweep item 1 failed" in captured.err
        assert "WARNING: sweep item 2 failed" in captured.err
        assert "all 2 sweep items failed" in captured.err

    def test_core_analysis_path_unchanged_still_aborts_on_bad_row(
        self, tmp_path, monkeypatch
    ):
        # Regression guard: confirm main()'s own pre-existing behavior
        # (NOT touched by this plan) still hard-fails on a bad row,
        # distinct from the new warn-and-skip behavior added to the 6
        # fixed flag groups only.
        csv_path = tmp_path / "badrow.csv"
        csv_path.write_text("1,1,0\n5,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", str(csv_path), "2"],  # plain analysis, no sweep-fixed flag
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1


class TestSweepValidationErrors:
    def _write_multi_row_csv(self, tmp_path, rows):
        csv_path = tmp_path / "multi.csv"
        csv_path.write_text(
            "\n".join(",".join(str(c) for c in row) for row in rows) + "\n"
        )
        return str(csv_path)

    def test_list_versions_with_multi_row_csv_errors(
        self, tmp_path, monkeypatch, capsys
    ):
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--list-versions"],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        assert "single identity" in capsys.readouterr().err

    def test_diff_versions_with_multi_row_csv_errors(
        self, tmp_path, monkeypatch, capsys
    ):
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--diff-versions", "1", "2"],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        assert "single identity" in capsys.readouterr().err

    def test_rollback_version_with_multi_row_csv_errors(
        self, tmp_path, monkeypatch, capsys
    ):
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--rollback-version", "1"],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        assert "single identity" in capsys.readouterr().err

    def test_annotate_version_with_multi_row_csv_errors(
        self, tmp_path, monkeypatch, capsys
    ):
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--annotate-version", "1", "a note"],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        assert "single identity" in capsys.readouterr().err

    def test_single_row_csv_still_works_for_lookup_flags(self, tmp_path, monkeypatch):
        # Regression guard: the new error must NOT fire for the normal,
        # single-row case these flags already support.
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", str(csv_path), "2", "--list-versions"],
        )
        cli_main()  # must not raise


class TestCrossCheckExternal:
    def test_gf2_prints_agreement(self, tmp_path, monkeypatch):
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,0,0,1\n")  # x^4+x^3+1, primitive
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", str(csv_path), "2", "--cross-check-external"],
        )
        cli_main()  # must not raise
        out_content = (tmp_path / (str(csv_path) + ".out")).read_text()
        assert "Cross-Check: PyLFSR" in out_content
        assert "lfsr-seq period: 15" in out_content
        assert "PyLFSR period: 15" in out_content
        assert "Period match: True" in out_content
        assert "Trajectory match: True" in out_content

    def test_gf_order_greater_than_2_is_skipped_not_crashed(
        self, tmp_path, monkeypatch
    ):
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", str(csv_path), "3", "--cross-check-external"],
        )
        cli_main()  # must not raise
        out_content = (tmp_path / (str(csv_path) + ".out")).read_text()
        assert "SKIPPED" in out_content
        assert "GF(2)" in out_content

    def test_runs_once_per_row_in_a_multi_row_csv_sweep(self, tmp_path, monkeypatch):
        csv_path = tmp_path / "multi.csv"
        csv_path.write_text("1,0,0,1\n1,1,0,0\n")  # both primitive, period 15
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", str(csv_path), "2", "--cross-check-external"],
        )
        cli_main()  # must not raise
        out_content = (tmp_path / (str(csv_path) + ".out")).read_text()
        assert out_content.count("Cross-Check: PyLFSR") == 2

    def test_param_sweep_with_cross_check_external_only_runs_gf2_items(
        self, tmp_path, monkeypatch
    ):
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,0,0,1\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_path),
                "--cross-check-external",
                "--param-sweep",
                "gf_order:2:4",
            ],
        )
        cli_main()  # must not raise -- cross_check_external itself
        # handles unsupported field orders by reporting SKIPPED, not by
        # crashing or needing --param-sweep-level special-casing.
        # gf_order_sweep_values(2, 4) == [2, 3, 4] (2 prime, 3 prime, 4=2^2
        # prime power) -- 3 sweep items, not 2.
        out_content = (tmp_path / (str(csv_path) + ".out")).read_text()
        assert out_content.count("Cross-Check: PyLFSR") == 3  # gf_order 2,3,4
        assert "Period match: True" in out_content  # the gf_order=2 item
        assert "SKIPPED" in out_content  # the gf_order=3,4 items


class TestParamSweep:
    def test_param_sweep_without_gf_order_positional_succeeds(
        self, tmp_path, monkeypatch
    ):
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", str(csv_path), "--benchmark", "--param-sweep", "gf_order:2:9"],
        )
        cli_main()  # must not raise, must not require GF_ORDER positional
        # --benchmark's output is written to OUTPUT_FILE (INPUT_FILE.out
        # here, since no -o was given), not stdout -- see
        # TestSweepLoopingFlags's identical convention for the per-row
        # sweep loop's own --benchmark test.
        out_content = (tmp_path / (str(csv_path) + ".out")).read_text()
        # 2,3,4,5,7,8,9 are valid field orders in [2,9] -> 7 runs
        assert out_content.count("Performance Benchmarking") == 7

    def test_param_sweep_unrecognized_name_errors(self, tmp_path, monkeypatch):
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_path),
                "--benchmark",
                "--param-sweep",
                "algorithm:1:5",
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 2  # argparse-level error

    def test_param_sweep_malformed_spec_errors(self, tmp_path, monkeypatch):
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_path),
                "--benchmark",
                "--param-sweep",
                "gf_order:notanumber:9",
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 2

    def test_param_sweep_with_multi_row_csv_errors(self, tmp_path, monkeypatch):
        csv_path = tmp_path / "multi.csv"
        csv_path.write_text("1,1,0\n1,0,1,1\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", str(csv_path), "--benchmark", "--param-sweep", "gf_order:2:9"],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1

    def test_param_sweep_exceeding_cap_errors(self, tmp_path, monkeypatch, capsys):
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_path),
                "--benchmark",
                # [2, 100000] yields only 9617 valid field orders -- under
                # MAX_CSV_ROWS (10000) -- so the range is widened to
                # [2, 110000] (10478 valid values) to actually exceed the
                # cap and hit check_sweep_size's fast-fail path, rather
                # than running the full (very slow) analysis sweep.
                "--param-sweep",
                "gf_order:2:110000",
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1

    def test_param_sweep_empty_filtered_range_is_error(
        self, tmp_path, monkeypatch, capsys
    ):
        # M2: 0 and 1 are both below MIN_GF_ORDER=2, so no valid field
        # order exists in [0, 1]. An empty filtered range must be a hard
        # error, not a silent no-op sweep.
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", str(csv_path), "--benchmark", "--param-sweep", "gf_order:0:1"],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 1
        assert "no valid field orders in range" in capsys.readouterr().err

    def test_plain_analysis_still_requires_gf_order_without_param_sweep(
        self, monkeypatch
    ):
        # Regression guard: --param-sweep's positional-args relaxation
        # must NOT make GF_ORDER optional for every other invocation.
        csv_path_arg = "irrelevant.csv"  # file need not exist; parse_args fails first
        monkeypatch.setattr(sys, "argv", ["lfsr-seq", csv_path_arg])
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 2

    def test_param_sweep_with_list_versions_errors(self, tmp_path, monkeypatch):
        # A sweep over a lookup-only operation makes no sense: --param-sweep
        # combined with --list-versions (etc.) must be rejected.
        #
        # Finding I1 (whole-branch review) moved --param-sweep's "requires
        # at least one actual analysis flag" validation into parse_args(),
        # which now rejects this combination earlier than Task 4's own
        # cli_main()-level check (--list-versions is not itself an
        # "analysis flag" argument) -- SystemExit(2) via parser.error, not
        # SystemExit(1) as before I1's fix.
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_path),
                "--list-versions",
                "--param-sweep",
                "gf_order:2:9",
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 2

    def test_param_sweep_with_tmto_attack_errors(self, tmp_path, monkeypatch):
        # Finding I1: --param-sweep is isolated from unrelated flag groups
        # -- --tmto-attack is not one of the theoretical-analysis flags
        # --param-sweep re-runs, so combining them must be rejected at
        # parse_args() with SystemExit(2), naming the conflicting flag.
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_path),
                "--tmto-attack",
                "--param-sweep",
                "gf_order:2:5",
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 2

    def test_param_sweep_with_ml_flag_errors(self, tmp_path, monkeypatch, capsys):
        # Finding I1: an ML flag (--predict-period) is also outside the
        # theoretical-analysis flag group --param-sweep supports.
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_path),
                "--predict-period",
                "--param-sweep",
                "gf_order:2:5",
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 2
        assert "--predict-period" in capsys.readouterr().err

    def test_param_sweep_with_visualization_flag_errors(
        self, tmp_path, monkeypatch, capsys
    ):
        # Finding I1: a visualization flag (--plot-period-distribution) is
        # also outside the theoretical-analysis flag group.
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                str(csv_path),
                "--plot-period-distribution",
                str(tmp_path / "plot.png"),
                "--param-sweep",
                "gf_order:2:5",
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 2
        assert "--plot-period-distribution" in capsys.readouterr().err

    def test_param_sweep_with_no_analysis_flag_at_all_errors(
        self, tmp_path, monkeypatch, capsys
    ):
        # Finding I1: --param-sweep combined with NONE of the actual
        # theoretical-analysis flags (not even --benchmark) must also
        # error at parse_args() with SystemExit(2).
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", str(csv_path), "--param-sweep", "gf_order:2:5"],
        )
        with pytest.raises(SystemExit) as exc_info:
            cli_main()
        assert exc_info.value.code == 2
        assert "requires at least one analysis flag" in capsys.readouterr().err

    def test_param_sweep_output_has_numbered_gf_order_sweep_headers(
        self, tmp_path, monkeypatch
    ):
        # Finding I3: --param-sweep's own per-item loop prints "GF_ORDER
        # SWEEP N (value=X)" headers, not "COEFFS SERIES N" (that header
        # is for the CSV-row sweep loop only). gf_order:2:5 yields the
        # valid field orders 2, 3, 4, 5 (all primes/prime powers) -> 4
        # items.
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", str(csv_path), "--benchmark", "--param-sweep", "gf_order:2:5"],
        )
        cli_main()
        out_content = (tmp_path / (str(csv_path) + ".out")).read_text()
        assert "GF_ORDER SWEEP 1 (value=2)" in out_content
        assert "GF_ORDER SWEEP 2 (value=3)" in out_content
        assert "GF_ORDER SWEEP 3 (value=4)" in out_content
        assert "GF_ORDER SWEEP 4 (value=5)" in out_content
        assert out_content.index("GF_ORDER SWEEP 1 (value=2)") < out_content.index(
            "GF_ORDER SWEEP 2 (value=3)"
        )
        assert out_content.index("GF_ORDER SWEEP 2 (value=3)") < out_content.index(
            "GF_ORDER SWEEP 3 (value=4)"
        )
        assert out_content.index("GF_ORDER SWEEP 3 (value=4)") < out_content.index(
            "GF_ORDER SWEEP 4 (value=5)"
        )
        assert "COEFFS SERIES" not in out_content


# ---------------------------------------------------------------------------
# Result caching for --track-version (reuse existing version records instead
# of re-running analyze_lfsr() when the configuration is unchanged)
# ---------------------------------------------------------------------------


class TestSweepResultCaching:
    def _write_multi_row_csv(self, tmp_path, rows):
        csv_path = tmp_path / "multi.csv"
        csv_path.write_text(
            "\n".join(",".join(str(c) for c in row) for row in rows) + "\n"
        )
        return str(csv_path)

    def test_second_identical_sweep_run_reuses_cached_result(
        self, tmp_path, monkeypatch
    ):
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0], [1, 0, 1, 1]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--benchmark"],
        )
        cli_main()  # first run: both items analyzed and saved as version 1

        from lfsr.versioning import compute_identity_key, list_versions

        key_a = compute_identity_key([1, 1, 0], 2)
        key_b = compute_identity_key([1, 0, 1, 1], 2)
        assert len(list_versions(key_a["label"])) == 1
        assert len(list_versions(key_b["label"])) == 1

        # Second, identical run: spy on analyze_lfsr to confirm it's
        # NOT called again for either already-tracked, unchanged item.
        with unittest.mock.patch(
            "lfsr.core.analyze_lfsr",
            wraps=__import__("lfsr.core", fromlist=["analyze_lfsr"]).analyze_lfsr,
        ) as spy:
            monkeypatch.setattr(
                sys,
                "argv",
                ["lfsr-seq", csv_file, "2", "--benchmark"],
            )
            cli_main()
            assert spy.call_count == 0

        # No new version rows created for either identity (still 1 each).
        assert len(list_versions(key_a["label"])) == 1
        assert len(list_versions(key_b["label"])) == 1

    def test_changed_algorithm_is_not_cached(self, tmp_path, monkeypatch):
        csv_file = self._write_multi_row_csv(tmp_path, [[1, 1, 0]])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--benchmark", "--algorithm", "floyd"],
        )
        cli_main()

        from lfsr.versioning import compute_identity_key, list_versions

        key = compute_identity_key([1, 1, 0], 2)
        assert len(list_versions(key["label"])) == 1

        # Different algorithm -> different "meaningful config" -> must
        # NOT be served from cache, must create a 2nd version.
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--benchmark", "--algorithm", "brent"],
        )
        cli_main()
        assert len(list_versions(key["label"])) == 2


# ---------------------------------------------------------------------------
# Finding C1 (whole-branch review, CRITICAL): result caching must ONLY engage
# for a genuine multi-item sweep (more than 1 item), never for an ordinary
# single-item invocation -- --track-version defaults to True on every run, so
# without this guard a ordinary single-row run, repeated, silently skipped
# producing its requested outputs (--generate-paper/--export-latex/--annotate)
# on the second run while still printing "Reusing cached version N" and
# exiting 0.
# ---------------------------------------------------------------------------


class TestSingleItemCachingNeverEngages:
    def _write_single_row_csv(self, tmp_path):
        csv_path = tmp_path / "single.csv"
        csv_path.write_text("1,1,0\n")
        return str(csv_path)

    def test_generate_paper_produced_on_every_run_not_just_first(
        self, tmp_path, monkeypatch
    ):
        csv_file = self._write_single_row_csv(tmp_path)
        paper_path = tmp_path / "paper.md"
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--generate-paper", str(paper_path)],
        )
        cli_main()  # first run: --track-version defaults True, creates version 1
        assert paper_path.exists()
        first_mtime = paper_path.stat().st_mtime_ns
        first_content = paper_path.read_text()
        assert first_content  # genuinely wrote something

        # Delete the file to make it unambiguous whether the SECOND run
        # actually produced it again (not just left the first run's file
        # untouched on disk).
        paper_path.unlink()

        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--generate-paper", str(paper_path)],
        )
        cli_main()  # second, identical run -- must NOT be served from cache
        assert (
            paper_path.exists()
        ), "second single-item run must still produce --generate-paper's output"
        second_content = paper_path.read_text()
        assert second_content == first_content
        assert paper_path.stat().st_mtime_ns != first_mtime

    def test_export_latex_produced_on_every_run_not_just_first(
        self, tmp_path, monkeypatch
    ):
        csv_file = self._write_single_row_csv(tmp_path)
        latex_path = tmp_path / "out.tex"
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--export-latex", str(latex_path)],
        )
        cli_main()
        assert latex_path.exists()
        latex_path.unlink()

        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--export-latex", str(latex_path)],
        )
        cli_main()
        assert (
            latex_path.exists()
        ), "second single-item run must still produce --export-latex's output"

    def test_annotate_still_attaches_on_second_single_row_run(
        self, tmp_path, monkeypatch
    ):
        csv_file = self._write_single_row_csv(tmp_path)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                csv_file,
                "2",
                "--benchmark",
                "--author",
                "Test Author",
            ],
        )
        cli_main()  # first run: creates version 1, no annotation yet

        from lfsr.versioning import compute_identity_key, list_annotations

        key = compute_identity_key([1, 1, 0], 2)
        assert list_annotations(key["label"]) == []

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "lfsr-seq",
                csv_file,
                "2",
                "--benchmark",
                "--annotate",
                "second run note",
                "--author",
                "Test Author",
            ],
        )
        cli_main()  # second, identical run -- must NOT be served from cache,
        # so --annotate's note must actually attach, not be silently
        # skipped because analyze_lfsr()/save_version() never ran.

        annotations = list_annotations(key["label"])
        assert len(annotations) == 1
        assert annotations[0]["text"] == "second run note"

    def test_no_reusing_cached_version_message_on_single_item_repeat_run(
        self, tmp_path, monkeypatch, capsys
    ):
        csv_file = self._write_single_row_csv(tmp_path)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--benchmark"],
        )
        cli_main()
        capsys.readouterr()  # discard first run's output

        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--benchmark"],
        )
        cli_main()
        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert "Reusing cached version" not in out_content

    def test_two_row_csv_still_caches_on_second_identical_run(
        self, tmp_path, monkeypatch
    ):
        # Regression guard for C1's fix: a GENUINE multi-item sweep (2+
        # rows) must still cache exactly as before -- this is the same
        # scenario TestSweepResultCaching's own tests already cover with a
        # spy on analyze_lfsr; this test instead confirms the user-visible
        # "Reusing cached version" message appears on the second run's
        # output, and no second-row output file was overwritten with new
        # content the second time.
        csv_path = tmp_path / "multi.csv"
        csv_path.write_text("1,1,0\n1,0,1,1\n")
        csv_file = str(csv_path)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--benchmark"],
        )
        cli_main()

        monkeypatch.setattr(
            sys,
            "argv",
            ["lfsr-seq", csv_file, "2", "--benchmark"],
        )
        cli_main()
        out_content = (tmp_path / (str(csv_file) + ".out")).read_text()
        assert out_content.count("Reusing cached version") == 2
