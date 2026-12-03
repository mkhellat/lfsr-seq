#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Sweep execution helpers for running one analysis across many LFSRs or
across a range of a swept parameter.

This module owns the shared logic the CLI's sweep-capable flag groups
all reuse: parsing a --param-sweep spec, filtering a numeric range down
to valid values for the one supported parameter (gf_order), capping
total sweep size, and wrapping one sweep item's work so a single
item's failure warns and is skipped rather than aborting the whole
sweep. It does not itself know about argparse, coefficient CSVs, or
any specific analysis function -- callers (cli.py) supply per-item
work as a zero-argument callable.
"""

import sys
from typing import Callable, FrozenSet, List, Tuple

from lfsr.constants import MAX_CSV_ROWS
from lfsr.field import is_valid_gf_order

SUPPORTED_SWEEP_PARAMS: FrozenSet[str] = frozenset({"gf_order"})


def parse_param_sweep_spec(spec: str) -> Tuple[str, int, int]:
    """
    Parse a "NAME:START:END" --param-sweep argument.

    Args:
        spec: The raw --param-sweep argument value

    Returns:
        (name, start, end) tuple

    Raises:
        ValueError: If spec is malformed (wrong part count, non-integer
            bounds, or start > end). Does not validate that `name` is
            a SUPPORTED_SWEEP_PARAMS member -- callers check that
            separately, since that error needs a different message.
    """
    parts = spec.split(":")
    if len(parts) != 3:
        raise ValueError(
            f"--param-sweep must be in the form NAME:START:END, got: {spec}"
        )

    name, start_str, end_str = parts
    try:
        start = int(start_str)
        end = int(end_str)
    except ValueError as exc:
        raise ValueError(
            f"--param-sweep START and END must be integers, got: {spec}"
        ) from exc

    if start > end:
        raise ValueError(f"--param-sweep START must be <= END, got: {spec}")

    return name, start, end


def gf_order_sweep_values(start: int, end: int) -> List[int]:
    """
    List every valid field order in [start, end] inclusive.

    Args:
        start: Range start (inclusive)
        end: Range end (inclusive)

    Returns:
        Ascending list of valid field orders (primes/prime powers) in
        range. Empty list if none are valid.

    Raises:
        ValueError: If the RAW range size (end - start + 1, before any
            primality filtering) exceeds MAX_CSV_ROWS. Checked first,
            before iterating/filtering, so a pathological input like
            "gf_order:2:10000000000" fails fast instead of hanging on
            primality checks for billions of candidate values.
    """
    raw_range_size = end - start + 1
    if raw_range_size > MAX_CSV_ROWS:
        raise ValueError(
            f"--param-sweep range [{start}, {end}] has {raw_range_size} "
            f"values, exceeding the maximum of {MAX_CSV_ROWS} -- refusing "
            "to scan it for valid field orders"
        )

    return [n for n in range(start, end + 1) if is_valid_gf_order(n)]


def check_sweep_size(item_count: int) -> None:
    """
    Raise if a sweep's total item count exceeds the project-wide cap.

    Args:
        item_count: Total number of items this sweep would process

    Raises:
        ValueError: If item_count exceeds MAX_CSV_ROWS
    """
    if item_count > MAX_CSV_ROWS:
        raise ValueError(
            f"Sweep has {item_count} items, exceeding the maximum of " f"{MAX_CSV_ROWS}"
        )


def run_sweep_item(item_index: int, fn: Callable[[], None]) -> bool:
    """
    Run one sweep item's work, warning and skipping on failure.

    Args:
        item_index: 1-based index of this item, for the warning message
        fn: Zero-argument callable performing this item's work

    Returns:
        True if fn() completed without raising, False if it raised
        (SystemExit or any Exception) -- the exception is never
        re-raised; it is converted to a stderr warning instead.
    """
    try:
        fn()
        return True
    except SystemExit as exc:
        reason = exc.code if isinstance(exc.code, str) else f"exit code {exc.code}"
        print(f"WARNING: sweep item {item_index} failed: {reason}", file=sys.stderr)
        return False
    except Exception as exc:
        print(f"WARNING: sweep item {item_index} failed: {exc}", file=sys.stderr)
        return False
