#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Tests for lfsr.cross_check -- the user-facing --cross-check-external
feature (promotes tests/test_cross_check_external.py's internal
validation logic to a real, reportable CLI result).
"""

import pytest

pylfsr = pytest.importorskip(
    "pylfsr", reason="pylfsr not installed (pip install lfsr-seq[cross-check])"
)

from lfsr.core import build_state_update_matrix  # noqa: E402
from lfsr.cross_check import HAS_PYLFSR, cross_check_external  # noqa: E402


def _build_matrix(coeffs, gf_order):
    C, _ = build_state_update_matrix(coeffs, gf_order)
    return C


class TestFieldOrderScope:
    def test_gf_order_greater_than_2_is_unsupported(self):
        C = _build_matrix([1, 1, 0], 3)
        result = cross_check_external([1, 1, 0], 3, C)
        assert result["performed"] is False
        assert result["field_order_supported"] is False

    def test_gf2_is_supported(self):
        C = _build_matrix([1, 0, 0, 1], 2)
        result = cross_check_external([1, 0, 0, 1], 2, C)
        assert result["field_order_supported"] is True


class TestCrossCheckAgreement:
    # Same cases already independently verified in
    # tests/test_cross_check_external.py.
    @pytest.mark.parametrize(
        "coeffs,expected_period",
        [
            ([1, 0, 0, 1], 15),  # x^4+x^3+1, primitive
            ([1, 1, 0, 0], 15),  # x^4+x+1, primitive
            ([1, 1, 1, 1], 5),  # x^4+x^3+x^2+x+1, irreducible, not primitive
        ],
    )
    def test_period_and_trajectory_agree_with_pylfsr(self, coeffs, expected_period):
        C = _build_matrix(coeffs, 2)
        result = cross_check_external(coeffs, 2, C)

        assert result["performed"] is True
        assert result["field_order_supported"] is True
        assert result["pylfsr_available"] is True
        assert result["lfsr_seq_period"] == expected_period
        assert result["pylfsr_period"] == expected_period
        assert result["period_match"] is True
        assert result["trajectory_match"] is True

    def test_result_dict_has_no_unexpected_keys_missing(self):
        C = _build_matrix([1, 0, 0, 1], 2)
        result = cross_check_external([1, 0, 0, 1], 2, C)
        for key in (
            "performed",
            "field_order_supported",
            "pylfsr_available",
            "period_match",
            "lfsr_seq_period",
            "pylfsr_period",
            "trajectory_match",
        ):
            assert key in result


class TestHasPylfsrFlag:
    def test_has_pylfsr_is_true_when_installed(self):
        # This whole test module is skipped via importorskip above if
        # pylfsr genuinely isn't installed, so if we got this far it's
        # available and the module-level flag must agree.
        assert HAS_PYLFSR is True
