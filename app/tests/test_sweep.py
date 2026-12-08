import sys

import pytest

from lfsr.sweep import (
    SUPPORTED_SWEEP_PARAMS,
    check_sweep_size,
    gf_order_sweep_values,
    parse_param_sweep_spec,
    run_sweep_item,
)
from lfsr.constants import MAX_CSV_ROWS


class TestParseParamSweepSpec:
    def test_parses_valid_spec(self):
        assert parse_param_sweep_spec("gf_order:2:31") == ("gf_order", 2, 31)

    def test_raises_on_wrong_part_count(self):
        with pytest.raises(ValueError):
            parse_param_sweep_spec("gf_order:2")
        with pytest.raises(ValueError):
            parse_param_sweep_spec("gf_order:2:31:extra")

    def test_raises_on_non_integer_bounds(self):
        with pytest.raises(ValueError):
            parse_param_sweep_spec("gf_order:abc:31")
        with pytest.raises(ValueError):
            parse_param_sweep_spec("gf_order:2:xyz")

    def test_raises_on_start_greater_than_end(self):
        with pytest.raises(ValueError):
            parse_param_sweep_spec("gf_order:31:2")


class TestSupportedSweepParams:
    def test_gf_order_is_supported(self):
        assert "gf_order" in SUPPORTED_SWEEP_PARAMS

    def test_unsupported_name_not_in_set(self):
        assert "algorithm" not in SUPPORTED_SWEEP_PARAMS
        assert "coefficients" not in SUPPORTED_SWEEP_PARAMS


class TestGfOrderSweepValues:
    def test_filters_to_valid_field_orders_only(self):
        # 2,3,4,5,7,8,9 are valid (prime or prime power); 6 is not.
        assert gf_order_sweep_values(2, 9) == [2, 3, 4, 5, 7, 8, 9]

    def test_empty_range_with_no_valid_values(self):
        # No valid field order exists between consecutive primes'
        # "gap" region for a tight-enough range; construct one that's
        # genuinely empty: between 2 primes with nothing valid between.
        assert gf_order_sweep_values(0, 1) == []

    def test_single_value_range(self):
        assert gf_order_sweep_values(5, 5) == [5]

    def test_oversized_raw_range_fails_fast_before_primality_scan(self):
        # M1: the RAW range (end - start + 1) is checked against
        # MAX_CSV_ROWS before any primality filtering, so an oversized
        # range must raise immediately rather than scanning it.
        import time

        # Pathological range from the function's own docstring: without
        # the raw-size check this would scan ~10^10 candidates.
        start = 2
        end = 10_000_000_000
        assert end - start + 1 > MAX_CSV_ROWS
        began = time.perf_counter()
        with pytest.raises(ValueError, match="exceeding the maximum") as exc_info:
            gf_order_sweep_values(start, end)
        elapsed = time.perf_counter() - began
        assert str(MAX_CSV_ROWS) in str(exc_info.value)
        assert elapsed < 2.0, f"fast-fail took {elapsed:.2f}s"


class TestCheckSweepSize:
    def test_under_cap_is_ok(self):
        check_sweep_size(10)  # must not raise

    def test_at_cap_is_ok(self):
        from lfsr.constants import MAX_CSV_ROWS

        check_sweep_size(MAX_CSV_ROWS)  # must not raise

    def test_over_cap_raises(self):
        from lfsr.constants import MAX_CSV_ROWS

        with pytest.raises(ValueError):
            check_sweep_size(MAX_CSV_ROWS + 1)


class TestRunSweepItem:
    def test_successful_item_returns_true(self):
        calls = []
        result = run_sweep_item(1, lambda: calls.append(1))
        assert result is True
        assert calls == [1]

    def test_failing_item_returns_false_and_warns(self, capsys):
        def boom():
            raise ValueError("deliberate failure")

        result = run_sweep_item(2, boom)
        captured = capsys.readouterr()

        assert result is False
        assert "WARNING" in captured.err
        assert "2" in captured.err

    def test_systemexit_item_returns_false_and_warns(self, capsys):
        def exits():
            sys.exit(1)

        result = run_sweep_item(3, exits)
        captured = capsys.readouterr()

        assert result is False
        assert "WARNING" in captured.err
        assert "3" in captured.err

    def test_does_not_propagate_exception(self):
        # The whole point: a failing item must not raise out of
        # run_sweep_item, so the caller's loop can continue.
        def boom():
            raise RuntimeError("should not propagate")

        result = run_sweep_item(1, boom)  # must not raise
        assert result is False
