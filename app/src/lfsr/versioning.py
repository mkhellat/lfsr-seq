#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Analysis versioning for LFSR analyses.

This module provides local, file-based version history tracking for
LFSR analyses, built on top of lfsr.reproducibility's report format:
identity-key derivation (grouping runs on the same LFSR), version
record storage, diffing between versions, and rollback (re-emitting a
prior version's exact config).
"""

import hashlib
from typing import Dict, List


def compute_identity_key(coefficients: List[int], field_order: int) -> Dict[str, str]:
    """
    Compute a deterministic identity key for an LFSR.

    Two runs on the same LFSR (same coefficients and field order) get
    the same identity key, regardless of what else differs between the
    runs (algorithm choice, flags, etc.) -- the LFSR itself is the
    grouping identity for version history.

    Args:
        coefficients: LFSR coefficient vector
        field_order: The field order (e.g. 2 for GF(2))

    Returns:
        Dict with "hash" (8 hex chars) and "label" (human-readable,
        filesystem-safe string combining field order, degree, and hash)
    """
    canonical = repr((field_order, tuple(coefficients)))
    full_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    short_hash = full_hash[:8]
    label = f"gf{field_order}_deg{len(coefficients)}_{short_hash}"
    return {"hash": short_hash, "label": label}
