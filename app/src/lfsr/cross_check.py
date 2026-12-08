#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Cross-check LFSR analysis results against an independent third-party
library (PyLFSR).

This promotes the internal-only validation logic in
tests/test_cross_check_external.py to a real, user-facing feature
(the --cross-check-external CLI flag): running the same LFSR through
PyLFSR and reporting whether its period and visited-state trajectory
agree with lfsr-seq's own result.

**Scope: GF(2) only.** PyLFSR hardcodes binary XOR logic with no
field-order parameter (confirmed by reading its installed source), so
it can only validate this project's GF(2) code paths.
"""

from typing import Any, Dict, List

try:
    import pylfsr

    HAS_PYLFSR = True
except ImportError:
    HAS_PYLFSR = False
    pylfsr = None


def _coeffs_to_pylfsr_fpoly(coeffs: List[int]) -> List[int]:
    """Map lfsr-seq coefficients to PyLFSR's fpoly tap-position list.

    See tests/test_cross_check_external.py's module docstring for the
    derivation and independent verification of this mapping.
    """
    d = len(coeffs)
    taps = [d] + [i for i in range(1, d) if coeffs[i] == 1]
    return sorted(taps, reverse=True)


def _lfsr_seq_trajectory(coefficients: List[int], C: Any) -> List[tuple]:
    """Walk lfsr-seq's own state trajectory from the canonical start
    state (1, 0, ..., 0), returning the list of visited states for one
    full cycle."""
    start_state = (1,) + (0,) * (len(coefficients) - 1)

    # C's own base ring gives us the right vector type to multiply by.
    from lfsr.sage_imports import GF, VectorSpace

    gf_order = C.base_ring().order()
    V = VectorSpace(GF(gf_order), len(coefficients))
    s = V(start_state)

    states = []
    seen = set()
    while tuple(s) not in seen:
        seen.add(tuple(s))
        states.append(tuple(s))
        s = s * C
    return states


def cross_check_external(
    coefficients: List[int], field_order: int, C: Any
) -> Dict[str, Any]:
    """
    Cross-check lfsr-seq's own period/state-trajectory result against
    PyLFSR, an independent third-party LFSR library.

    Args:
        coefficients: LFSR coefficient vector
        field_order: The field order this LFSR was analyzed over
        C: The state update matrix already built for this LFSR (same
            matrix lfsr-seq's own analysis used)

    Returns:
        Dict with: "performed" (bool, True only if the cross-check
        actually ran), "field_order_supported" (bool, False for any
        field_order != 2), "pylfsr_available" (bool), "period_match"
        (bool or None if not performed), "lfsr_seq_period" (int or
        None), "pylfsr_period" (int or None), "trajectory_match" (bool
        or None if not performed).
    """
    result: Dict[str, Any] = {
        "performed": False,
        "field_order_supported": field_order == 2,
        "pylfsr_available": HAS_PYLFSR,
        "period_match": None,
        "lfsr_seq_period": None,
        "pylfsr_period": None,
        "trajectory_match": None,
    }

    if field_order != 2 or not HAS_PYLFSR:
        return result

    lfsr_seq_states = _lfsr_seq_trajectory(coefficients, C)
    lfsr_seq_period = len(lfsr_seq_states)

    fpoly = _coeffs_to_pylfsr_fpoly(coefficients)
    start_tuple = (1,) + (0,) * (len(coefficients) - 1)
    L = pylfsr.LFSR(fpoly=fpoly, initstate=list(start_tuple), conf="fibonacci")
    pylfsr_states = []
    for _ in range(lfsr_seq_period):
        pylfsr_states.append(tuple(int(x) for x in L.state))
        L.next()
    pylfsr_period = len(pylfsr_states)

    # lfsr-seq's trajectory and PyLFSR's trajectory traverse the same
    # cycle in opposite directions (same starting state, reversed
    # remaining order) -- see test_cross_check_external.py's module
    # docstring for the full structural explanation.
    reversed_lfsr_seq = lfsr_seq_states[:1] + lfsr_seq_states[1:][::-1]

    result["performed"] = True
    result["lfsr_seq_period"] = lfsr_seq_period
    result["pylfsr_period"] = pylfsr_period
    result["period_match"] = lfsr_seq_period == pylfsr_period
    result["trajectory_match"] = reversed_lfsr_seq == pylfsr_states
    return result
