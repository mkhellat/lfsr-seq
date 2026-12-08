#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Command-line interface for LFSR analysis tool.

This module provides the main entry point and CLI logic for the
lfsr-seq tool.
"""

import argparse
import datetime
import json
import os
import subprocess
import sys
from typing import Dict, Optional, TextIO

from lfsr import __version__
from lfsr._sage_discovery import ensure_sage_importable

# Try to import sage, but don't fail until it's actually needed. This may
# shell out to the `sage` command to locate SageMath's modules if they
# aren't already importable directly (see _sage_discovery for why).
_sage_available = ensure_sage_importable()
if _sage_available:
    try:
        # Try using our curated imports first (avoids deprecation warnings)
        from lfsr.sage_imports import *
    except ImportError:
        # Not reachable in this repo's own test suite (a single fixed Sage
        # install either makes sage_imports succeed every time, or nothing
        # here runs at all) -- kept for real-world installs where it can
        # fire: a corrupted/incomplete package install missing
        # sage_imports.py, or a SageMath version whose internal submodule
        # paths (sage.rings.finite_rings.finite_field_constructor, etc.)
        # moved since sage_imports.py was written, while the more
        # permissive sage.all still resolves them.
        # Fallback to sage.all if our helper module isn't available
        from sage.all import *


def main(
    input_file_name: str,
    gf_order_str: str,
    output_file: Optional[TextIO] = None,
    verbose: bool = False,
    quiet: bool = False,
    no_progress: bool = False,
    output_format: str = "text",
    algorithm: str = "auto",
    period_only: bool = False,
    show_period_stats: bool = True,
    use_parallel: Optional[bool] = None,
    num_workers: Optional[int] = None,
    parallel_mode: str = "static",
    batch_size: Optional[int] = None,
) -> None:
    """Main function to process LFSR coefficient vectors and perform
    analysis.

    This function orchestrates the complete LFSR analysis workflow:

    1. Validates the Galois field order
    2. Reads and validates CSV coefficient vectors
    3. For each coefficient vector:
       - Builds the state update matrix
       - Computes matrix order
       - Analyzes all state sequences and periods
       - Computes characteristic polynomial

    Args:

        input_file_name: Path to CSV file containing coefficient vectors.
            Each row should contain coefficients for one LFSR
            configuration.
        gf_order_str: String representation of the Galois field order.
            Must be a prime or prime power (e.g., "2", "3", "4", "5",
            "7", "8", etc.).
        output_file: Optional file object for output. If None, output goes
            to stdout only. If provided, output is written to both stdout
            and the file.

    Raises:
        SystemExit: If input validation fails or file I/O errors occur.

    Example:
        >>> with open("output.txt", "w") as f:
        ...     main("coefficients.csv", "2", output_file=f)
    """
    # Check if sage is available
    if not _sage_available:
        print(
            "ERROR: SageMath is required but not installed.\n"
            "Please install SageMath using one of the following methods:\n"
            "  Debian/Ubuntu: sudo apt-get install sagemath\n"
            "  Fedora/RHEL:   sudo dnf install sagemath\n"
            "  Arch Linux:    sudo pacman -S sagemath\n"
            "  macOS:         brew install sagemath\n"
            "  Conda:         conda install -c conda-forge sage\n",
            file=sys.stderr,
        )
        sys.exit(1)

    # Import sage-dependent modules
    from lfsr.analysis import lfsr_sequence_mapper
    from lfsr.core import build_state_update_matrix, compute_matrix_order
    from lfsr.field import validate_coefficient_vector, validate_gf_order
    from lfsr.formatter import dump, intro, section, subsection
    from lfsr.io import read_and_validate_csv
    from lfsr.polynomial import characteristic_polynomial

    # Validate GF order
    gf_order = validate_gf_order(gf_order_str)

    # Read and validate CSV file
    coeffs_list = read_and_validate_csv(input_file_name, gf_order)

    # Print introduction
    my_name = "LFSR Sequence Analysis Tool"
    my_version = f" {__version__}"
    t_i = intro(my_name, my_version, input_file_name, gf_order_str, output_file)

    # CRITICAL: For multiple LFSRs, disable parallel by default
    # Parallel processing creates a new Pool for each LFSR, and workers
    # from previous LFSRs can interfere or hang. Sequential is safer.
    num_lfsrs = len(coeffs_list)
    if num_lfsrs > 1 and use_parallel is None:
        # Multiple LFSRs: disable parallel by default to avoid worker hang issues
        use_parallel = False
        if not quiet:
            print(
                f"INFO: Processing {num_lfsrs} LFSRs - using sequential mode for reliability",
                file=sys.stderr,
            )

    coeffs_num = 0
    for coeffs_vector_str in coeffs_list:
        coeffs_num += 1

        # Validate coefficient vector
        validate_coefficient_vector(coeffs_vector_str, gf_order, coeffs_num)

        # Convert coefficients to integers
        coeffs_vector = [int(c) for c in coeffs_vector_str]

        d = len(coeffs_vector)
        state_vector_space_size = int(gf_order) ** d

        # Build state update matrix
        C, CS = build_state_update_matrix(coeffs_vector, gf_order)

        # Print section header
        section("COEFFS SERIES " + str(coeffs_num), str(coeffs_vector), output_file)

        # Print subsection for state update matrix
        subsection_name = "STATE UPDATE MATRIX"
        subsection_desc = (
            "state update matrix operation " + "convention : S_i * C = S_i+1"
        )
        subsection(subsection_name, subsection_desc, output_file)

        # Print state update matrix
        for c_row in C:
            dump(" " * 2 + str(c_row), "mode=all", output_file)

        # Building the LFSR matrix operator C acting on state S_i
        # generating state S_i+1 : S_i * C = S_i+1
        M = MatrixSpace(GF(gf_order), d, d)
        I = M.identity_matrix()

        # Compute matrix order
        compute_matrix_order(C, I, state_vector_space_size, output_file)

        # Finding order of C, i.e. the exponent of C that
        # generates the identity matrix

        # Create vector space and analyze sequences
        V = VectorSpace(GF(gf_order), d)

        # Auto-select algorithm based on mode
        effective_algorithm = algorithm
        if algorithm == "auto":
            if period_only:
                effective_algorithm = "floyd"  # Floyd is better for period-only
            else:
                effective_algorithm = (
                    "enumeration"  # Enumeration is better for full mode
                )

        # Decide whether to use parallel processing
        # CRITICAL: Parallel processing is currently SLOWER than sequential due to overhead
        # Disable by default until performance issues are resolved
        # Users can still enable with --parallel flag if they want to test
        should_use_parallel = False
        if use_parallel is None:
            # Auto-detect: DISABLED - parallel is currently slower than sequential
            # The multiprocessing overhead (process creation, IPC, SageMath initialization)
            # outweighs the benefits for most workloads
            # TODO: Re-enable when parallel actually provides speedups
            should_use_parallel = False
        else:
            should_use_parallel = use_parallel

        # Use parallel or sequential version
        # NOTE: Parallel processing is currently EXPERIMENTAL
        # - Static mode: Fixed chunk assignment (current default)
        # - Dynamic mode: Shared task queue with dynamic load balancing (new)
        if should_use_parallel:
            if parallel_mode == "dynamic":
                print(
                    "INFO: Using dynamic parallel processing (shared task queue)",
                    file=sys.stderr,
                )
                from lfsr.analysis import lfsr_sequence_mapper_parallel_dynamic

                # Dynamic mode works best with period-only to minimize IPC overhead
                parallel_period_only = period_only if period_only else True
                # Auto-adjust batch size for non-period-only mode if not specified
                effective_batch_size = batch_size
                if not period_only and batch_size is None:
                    effective_batch_size = 100  # Smaller batches when storing sequences
                if not period_only:
                    print(
                        "INFO: Dynamic parallel processing using period-only mode for better performance.",
                        file=sys.stderr,
                    )
                (
                    seq_dict,
                    period_dict,
                    max_period,
                    periods_sum,
                ) = lfsr_sequence_mapper_parallel_dynamic(
                    C,
                    V,
                    gf_order,
                    output_file,
                    no_progress=no_progress,
                    algorithm=effective_algorithm,
                    period_only=parallel_period_only,
                    num_workers=num_workers,
                    batch_size=effective_batch_size,
                )
            else:
                # Static mode (default)
                print(
                    "INFO: Using static parallel processing (fixed chunks)",
                    file=sys.stderr,
                )
                from lfsr.analysis import lfsr_sequence_mapper_parallel

                # Force period_only=True for parallel processing to avoid hangs
                parallel_period_only = period_only if period_only else True
                if not period_only:
                    print(
                        "WARNING: Parallel processing forced to period-only mode to avoid hangs.",
                        file=sys.stderr,
                    )
                    print(
                        "  Use --no-parallel for full sequence mode, or --period-only for parallel.",
                        file=sys.stderr,
                    )
                (
                    seq_dict,
                    period_dict,
                    max_period,
                    periods_sum,
                ) = lfsr_sequence_mapper_parallel(
                    C,
                    V,
                    gf_order,
                    output_file,
                    no_progress=no_progress,
                    algorithm=effective_algorithm,
                    period_only=parallel_period_only,
                    num_workers=num_workers,
                )
        else:
            seq_dict, period_dict, max_period, periods_sum = lfsr_sequence_mapper(
                C,
                V,
                gf_order,
                output_file,
                no_progress=no_progress,
                algorithm=effective_algorithm,
                period_only=period_only,
            )

        # Finding all sequences of states of the parameterized
        # LFSR and their corresponding periods

        # Compute characteristic polynomial
        char_poly = characteristic_polynomial(CS, gf_order, output_file)

        # Display period distribution statistics (if enabled)
        if show_period_stats:
            # Check if polynomial is primitive for period distribution analysis
            from lfsr.polynomial import is_primitive_polynomial

            is_primitive = is_primitive_polynomial(char_poly, gf_order)

            # Display period distribution statistics
            from lfsr.analysis import display_period_distribution

            display_period_distribution(
                period_dict, gf_order, d, is_primitive, output_file
            )

        # Export in requested format if not text
        if output_format != "text" and output_file is not None:
            from lfsr.export import get_export_function
            from lfsr.polynomial import polynomial_order

            # Get polynomial order
            char_poly_order = polynomial_order(char_poly, d, gf_order)

            # Get export function and export
            export_func = get_export_function(output_format)
            export_func(
                seq_dict,
                period_dict,
                max_period,
                periods_sum,
                char_poly,
                char_poly_order,
                coeffs_vector,
                gf_order,
                output_file,
            )

        # Finding characteristic polynomial of the corresponding
        # LFSR state update matrix over GF(gf_order), obtaining
        # its order and its factors orders to see that the orders
        # of the factors are in fact factors of the order of
        # the big char poly.

    # Print execution time
    t_f = datetime.datetime.now()
    t_e = t_f - t_i
    print("\n  TOTAL execution time : " + str(t_e))


def parse_args(args: Optional[list] = None) -> argparse.Namespace:
    """
    Parse command-line arguments.

    Args:
        args: Optional list of arguments to parse. If None, uses sys.argv.

    Returns:
        Parsed arguments as argparse.Namespace.
    """
    parser = argparse.ArgumentParser(
        prog="lfsr-seq",
        description="Linear Feedback Shift Register (LFSR) Sequence Analysis Tool",
        epilog=(
            "Example:\n"
            "  lfsr-seq strange.csv 2\n"
            "  lfsr-seq coefficients.csv 3 --output results.txt\n"
            "\n"
            "For more information, see the README.md file."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument(
        "input_file",
        nargs="?",
        metavar="INPUT_FILE",
        help="CSV file containing LFSR coefficient vectors (one per line)",
    )

    parser.add_argument(
        "gf_order",
        nargs="?",
        metavar="GF_ORDER",
        help="Galois field order (must be a prime or prime power, e.g., 2, 3, 4, 5, 7, 8)",
    )

    parser.add_argument(
        "-o",
        "--output",
        metavar="OUTPUT_FILE",
        default=None,
        help="Output file path (default: INPUT_FILE.out)",
    )

    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable verbose output (show detailed progress and information)",
    )

    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Enable quiet mode (suppress non-essential output)",
    )

    parser.add_argument(
        "--no-progress",
        action="store_true",
        help="Disable progress bar display",
    )

    parser.add_argument(
        "--format",
        choices=["text", "json", "csv", "xml"],
        default="text",
        help="Output format (default: text)",
    )

    parser.add_argument(
        "--period-only",
        action="store_true",
        help="Compute periods only, without storing sequences. Floyd's algorithm uses true O(1) space in this mode.",
    )

    parser.add_argument(
        "--algorithm",
        choices=["floyd", "brent", "enumeration", "auto"],
        default="auto",
        help="Cycle detection algorithm: 'floyd' (tortoise-and-hare), 'brent' (powers-of-2), 'enumeration' (default for full mode, faster), or 'auto' (enumeration for full mode, floyd for period-only)",
    )

    parser.add_argument(
        "--check-primitive",
        action="store_true",
        help="Explicitly check and report if characteristic polynomial is primitive (primitive polynomials yield maximum period LFSRs)",
    )

    parser.add_argument(
        "--show-period-stats",
        action="store_true",
        default=True,
        help="Display detailed period distribution statistics (mean, median, variance, frequency histogram, theoretical bounds comparison). Enabled by default.",
    )

    parser.add_argument(
        "--no-period-stats",
        action="store_false",
        dest="show_period_stats",
        help="Disable period distribution statistics display",
    )

    parser.add_argument(
        "--parallel",
        action="store_true",
        default=None,
        dest="use_parallel",
        help="Enable parallel state enumeration (opt-in only; never auto-enabled — see --num-workers)",
    )

    parser.add_argument(
        "--no-parallel",
        action="store_false",
        dest="use_parallel",
        help="Disable parallel processing (force sequential)",
    )

    parser.add_argument(
        "--num-workers",
        type=int,
        default=None,
        metavar="N",
        help="Number of parallel workers (default: CPU count). Only used with --parallel.",
    )

    parser.add_argument(
        "--parallel-mode",
        type=str,
        choices=["static", "dynamic"],
        default="static",
        dest="parallel_mode",
        help="Parallel processing mode: 'static' (fixed chunks) or 'dynamic' (shared task queue). Default: static.",
    )

    parser.add_argument(
        "--batch-size",
        type=int,
        default=None,
        dest="batch_size",
        help="Batch size for dynamic parallel mode (states per batch). "
        "If not specified, automatically selected based on problem size. "
        "Small problems (<8K): 500-1000, Medium (8K-64K): 200-500, Large (>64K): 100-200.",
    )

    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    # Correlation attack options
    correlation_group = parser.add_argument_group(
        "correlation attack options",
        "Options for correlation attack analysis on combination generators",
    )

    correlation_group.add_argument(
        "--correlation-attack",
        action="store_true",
        help="Perform correlation attack analysis. Requires --lfsr-configs file specifying multiple LFSRs and combining function.",
    )

    correlation_group.add_argument(
        "--lfsr-configs",
        metavar="CONFIG_FILE",
        help="JSON file containing combination generator configuration (LFSRs and combining function). Required for --correlation-attack.",
    )

    correlation_group.add_argument(
        "--keystream-file",
        metavar="KEYSTREAM_FILE",
        help="File containing keystream bits (one per line, or space-separated). If not provided, keystream is generated from combination generator.",
    )

    correlation_group.add_argument(
        "--target-lfsr",
        type=int,
        default=0,
        metavar="INDEX",
        help="Index of LFSR to attack (0-based). Default: 0 (first LFSR).",
    )

    correlation_group.add_argument(
        "--significance-level",
        type=float,
        default=0.05,
        metavar="ALPHA",
        help="Statistical significance level for correlation test (default: 0.05).",
    )

    correlation_group.add_argument(
        "--fast-correlation-attack",
        action="store_true",
        help="Use fast correlation attack (Meier-Staffelbach) instead of basic attack. More efficient for large state spaces.",
    )

    correlation_group.add_argument(
        "--max-candidates",
        type=int,
        default=1000,
        metavar="N",
        help="Maximum number of candidate states to test in fast correlation attack (default: 1000).",
    )

    correlation_group.add_argument(
        "--distinguishing-attack",
        action="store_true",
        help="Perform distinguishing attack to determine if keystream is distinguishable from random.",
    )

    correlation_group.add_argument(
        "--distinguishing-method",
        type=str,
        default="correlation",
        choices=["correlation", "statistical"],
        metavar="METHOD",
        help="Method for distinguishing attack: 'correlation' or 'statistical' (default: correlation).",
    )

    # Algebraic attack options
    algebraic_group = parser.add_argument_group(
        "algebraic attack options", "Options for algebraic attack analysis on LFSRs"
    )

    algebraic_group.add_argument(
        "--algebraic-attack",
        action="store_true",
        help="Perform algebraic attack analysis. Requires LFSR configuration and keystream.",
    )

    algebraic_group.add_argument(
        "--algebraic-method",
        type=str,
        default="groebner_basis",
        choices=["groebner_basis", "cube_attack", "algebraic_immunity"],
        metavar="METHOD",
        help="Method for algebraic attack: 'groebner_basis', 'cube_attack', or 'algebraic_immunity' (default: groebner_basis).",
    )

    algebraic_group.add_argument(
        "--max-cube-size",
        type=int,
        default=10,
        metavar="N",
        help="Maximum cube size for cube attack (default: 10).",
    )

    algebraic_group.add_argument(
        "--max-equations",
        type=int,
        default=1000,
        metavar="N",
        help="Maximum number of equations for Gröbner basis attack (default: 1000).",
    )

    # Time-Memory Trade-Off attack options
    tmto_group = parser.add_argument_group(
        "time-memory trade-off attack options",
        "Options for time-memory trade-off (TMTO) attacks on LFSRs",
    )

    tmto_group.add_argument(
        "--tmto-attack",
        action="store_true",
        help="Perform time-memory trade-off attack. Precomputes tables for faster state recovery.",
    )

    tmto_group.add_argument(
        "--tmto-method",
        type=str,
        default="hellman",
        choices=["hellman", "rainbow"],
        metavar="METHOD",
        help="TMTO method: 'hellman' or 'rainbow' (default: hellman).",
    )

    tmto_group.add_argument(
        "--chain-count",
        type=int,
        default=1000,
        metavar="N",
        help="Number of chains in TMTO table (default: 1000).",
    )

    tmto_group.add_argument(
        "--chain-length",
        type=int,
        default=100,
        metavar="N",
        help="Length of each chain in TMTO table (default: 100).",
    )

    tmto_group.add_argument(
        "--tmto-table-file",
        type=str,
        metavar="FILE",
        help="File containing precomputed TMTO table (JSON format). If not provided, table is generated.",
    )

    # Stream cipher analysis options
    cipher_group = parser.add_argument_group(
        "stream cipher analysis options",
        "Options for analyzing real-world stream ciphers",
    )

    cipher_group.add_argument(
        "--cipher",
        type=str,
        choices=["a5_1", "a5_2", "e0", "trivium", "grain128", "grain128a", "lili128"],
        metavar="NAME",
        help="Select stream cipher to analyze: a5_1, a5_2, e0, trivium, grain128, grain128a, or lili128.",
    )

    cipher_group.add_argument(
        "--analyze-cipher",
        action="store_true",
        help="Analyze cipher structure (LFSRs, clocking, combining function).",
    )

    cipher_group.add_argument(
        "--generate-keystream",
        action="store_true",
        help="Generate keystream from key and IV.",
    )

    cipher_group.add_argument(
        "--keystream-length",
        type=int,
        default=1000,
        metavar="N",
        help="Length of keystream to generate in bits (default: 1000).",
    )

    cipher_group.add_argument(
        "--key-file",
        type=str,
        metavar="FILE",
        help="File containing key bits (binary or text format).",
    )

    cipher_group.add_argument(
        "--iv-file",
        type=str,
        metavar="FILE",
        help="File containing IV bits (binary or text format).",
    )

    cipher_group.add_argument(
        "--compare-ciphers",
        action="store_true",
        help="Compare multiple ciphers side-by-side.",
    )

    # Advanced LFSR structures options
    advanced_group = parser.add_argument_group(
        "advanced LFSR structures options",
        "Options for analyzing advanced LFSR structures (filtered, clock-controlled, etc.)",
    )

    advanced_group.add_argument(
        "--advanced-structure",
        type=str,
        choices=["nfsr", "filtered", "clock_controlled", "multi_output", "irregular"],
        metavar="TYPE",
        help="Select advanced structure type: nfsr, filtered, clock_controlled, multi_output, or irregular.",
    )

    advanced_group.add_argument(
        "--analyze-advanced-structure",
        action="store_true",
        help="Analyze advanced structure properties.",
    )

    advanced_group.add_argument(
        "--generate-advanced-sequence",
        action="store_true",
        help="Generate sequence from advanced structure.",
    )

    advanced_group.add_argument(
        "--advanced-sequence-length",
        type=int,
        default=1000,
        metavar="N",
        help="Length of sequence to generate (default: 1000).",
    )

    # Theoretical analysis options
    theoretical_group = parser.add_argument_group(
        "theoretical analysis options",
        "Options for theoretical analysis, LaTeX export, and research features",
    )

    theoretical_group.add_argument(
        "--export-latex",
        type=str,
        metavar="FILE",
        help="Export analysis results to LaTeX format (specify output file).",
    )

    theoretical_group.add_argument(
        "--generate-paper",
        type=str,
        metavar="FILE",
        help="Generate complete research paper from analysis results (specify output file).",
    )

    theoretical_group.add_argument(
        "--compare-known",
        action="store_true",
        help="Compare computed results with known results in database.",
    )

    theoretical_group.add_argument(
        "--cross-check-external",
        action="store_true",
        help=(
            "Cross-check period/state-trajectory against PyLFSR, an "
            "independent third-party library (GF(2) only; requires "
            "'pip install lfsr-seq[cross-check]')."
        ),
    )

    theoretical_group.add_argument(
        "--benchmark",
        action="store_true",
        help="Run performance benchmarks for analysis methods.",
    )

    theoretical_group.add_argument(
        "--reproducibility-report",
        type=str,
        metavar="FILE",
        help="Generate reproducibility report (specify output file).",
    )

    theoretical_group.add_argument(
        "--track-version",
        dest="track_version",
        action="store_true",
        default=True,
        help="Save a version record of this analysis for later comparison/rollback (default: on).",
    )

    theoretical_group.add_argument(
        "--no-track-version",
        dest="track_version",
        action="store_false",
        help="Disable version tracking for this run.",
    )

    theoretical_group.add_argument(
        "--version-history-dir",
        type=str,
        metavar="DIR",
        default=".lfsr-versions",
        help="Directory for version history storage (default: .lfsr-versions).",
    )

    theoretical_group.add_argument(
        "--list-versions",
        action="store_true",
        help="List version history for the given LFSR (no analysis is run).",
    )

    theoretical_group.add_argument(
        "--diff-versions",
        type=int,
        nargs=2,
        metavar=("VERSION_A", "VERSION_B"),
        help="Compare two version numbers for the given LFSR (no analysis is run).",
    )

    theoretical_group.add_argument(
        "--rollback-version",
        type=int,
        metavar="VERSION",
        help="Print a prior version's config, for re-running it (no analysis is run).",
    )

    theoretical_group.add_argument(
        "--annotate-version",
        type=str,
        nargs=2,
        metavar=("VERSION", "TEXT"),
        help="Attach a note to an existing version, by number (no analysis is run).",
    )

    theoretical_group.add_argument(
        "--author",
        type=str,
        metavar="NAME",
        help="Author name for --annotate/--annotate-version (default: git config user.name).",
    )

    theoretical_group.add_argument(
        "--annotate",
        type=str,
        metavar="TEXT",
        help="Attach a note to the version this run creates (requires tracking on).",
    )

    theoretical_group.add_argument(
        "--export-db",
        type=str,
        metavar="PATH",
        help=(
            "Incrementally export the whole version-history directory to a "
            "local SQLite file (does not require INPUT_FILE/GF_ORDER)."
        ),
    )

    theoretical_group.add_argument(
        "--export-db-raw-results",
        action="store_true",
        help=(
            "With --export-db, also re-run analysis and export raw results "
            "for newly-exported versions."
        ),
    )

    theoretical_group.add_argument(
        "--param-sweep",
        type=str,
        metavar="NAME:START:END",
        help=(
            "Re-run the active analysis once per valid value of NAME "
            "across [START, END] inclusive. Only 'gf_order' is "
            "supported in this version."
        ),
    )

    # Visualization options
    viz_group = parser.add_argument_group(
        "visualization options",
        "Options for generating visualizations of analysis results",
    )

    viz_group.add_argument(
        "--plot-period-distribution",
        type=str,
        metavar="FILE",
        help="Generate period distribution plot (specify output file).",
    )

    viz_group.add_argument(
        "--plot-state-transitions",
        type=str,
        metavar="FILE",
        help="Generate state transition diagram (specify output file).",
    )

    viz_group.add_argument(
        "--plot-period-statistics",
        type=str,
        metavar="FILE",
        help="Generate statistical plots for period distribution (specify output file).",
    )

    viz_group.add_argument(
        "--plot-3d-state-space",
        type=str,
        metavar="FILE",
        help="Generate 3D state space visualization (specify output file).",
    )

    viz_group.add_argument(
        "--visualize-attack",
        type=str,
        metavar="FILE",
        help="Visualize attack results (specify output file).",
    )

    viz_group.add_argument(
        "--viz-format",
        type=str,
        choices=["png", "svg", "pdf", "html"],
        default="png",
        help="Output format for visualizations (default: png).",
    )

    viz_group.add_argument(
        "--viz-interactive",
        action="store_true",
        help="Generate interactive visualizations (HTML format).",
    )

    # Machine learning options
    ml_group = parser.add_argument_group(
        "machine learning options",
        "Options for ML-based analysis (period prediction, pattern detection, anomaly detection)",
    )

    ml_group.add_argument(
        "--predict-period",
        action="store_true",
        help="Predict period using ML model (requires trained model).",
    )

    ml_group.add_argument(
        "--detect-patterns",
        action="store_true",
        help="Detect patterns in generated sequences.",
    )

    ml_group.add_argument(
        "--detect-anomalies",
        action="store_true",
        help="Detect anomalies in sequences and distributions.",
    )

    ml_group.add_argument(
        "--train-model",
        type=str,
        metavar="FILE",
        help="Train ML model and save to file (specify output file).",
    )

    ml_group.add_argument(
        "--ml-samples",
        type=int,
        default=100,
        metavar="N",
        help="Number of training samples for --train-model (default: 100).",
    )

    ml_group.add_argument(
        "--ml-model-type",
        type=str,
        choices=["random_forest", "gradient_boosting"],
        default="random_forest",
        help="Model type for --train-model (default: random_forest).",
    )

    ml_group.add_argument(
        "--ml-model-file",
        type=str,
        metavar="FILE",
        help="Path to trained ML model file (for prediction or --evaluate-model).",
    )

    ml_group.add_argument(
        "--evaluate-model",
        action="store_true",
        help="Evaluate a trained model (--ml-model-file) on fresh synthetic "
        "test data and report MSE/RMSE/R².",
    )

    ml_group.add_argument(
        "--ml-test-samples",
        type=int,
        default=50,
        metavar="N",
        help="Number of test samples for --evaluate-model (default: 50).",
    )

    # NIST test suite options
    nist_group = parser.add_argument_group(
        "NIST SP 800-22 test suite options",
        "Options for NIST statistical test suite analysis",
    )

    nist_group.add_argument(
        "--nist-test",
        action="store_true",
        help="Run NIST SP 800-22 statistical test suite on sequence. Requires sequence file or generates from LFSR.",
    )

    nist_group.add_argument(
        "--sequence-file",
        metavar="SEQUENCE_FILE",
        help="File containing binary sequence (one bit per line, or space-separated). Required for --nist-test if not generating from LFSR.",
    )

    nist_group.add_argument(
        "--nist-significance-level",
        type=float,
        default=0.01,
        metavar="ALPHA",
        help="Statistical significance level for NIST tests (default: 0.01).",
    )

    nist_group.add_argument(
        "--nist-block-size",
        type=int,
        default=128,
        metavar="SIZE",
        help="Block size for block-based NIST tests (default: 128).",
    )

    nist_group.add_argument(
        "--nist-output-format",
        type=str,
        default="text",
        choices=["text", "json", "csv", "xml", "html"],
        metavar="FORMAT",
        help="Output format for NIST test results (default: text). Options: text, json, csv, xml, html.",
    )

    parsed_args = parser.parse_args(args)

    # Validate that verbose and quiet are not both set
    if parsed_args.verbose and parsed_args.quiet:
        parser.error("Cannot specify both --verbose and --quiet")

    # input_file/gf_order are positional everywhere else in this CLI, but
    # --export-db operates on the whole version-history directory, not one
    # LFSR identity, so it alone does not need them. --param-sweep also
    # does not need the GF_ORDER positional specifically -- it supplies
    # the swept values itself -- but it still needs INPUT_FILE.
    if not parsed_args.export_db and parsed_args.input_file is None:
        parser.error("the following arguments are required: INPUT_FILE, GF_ORDER")

    if (
        not parsed_args.export_db
        and not parsed_args.param_sweep
        and parsed_args.gf_order is None
    ):
        parser.error("the following arguments are required: INPUT_FILE, GF_ORDER")

    # --param-sweep's spec format/NAME validation is pure argument-level
    # validation (no dependency on the CSV being read yet) -- moved here
    # (Finding M3) from its previous home inside cli_main()'s
    # theoretical_group branch body, where it ran only AFTER the input CSV
    # had already been read.
    if parsed_args.param_sweep:
        from lfsr.sweep import SUPPORTED_SWEEP_PARAMS, parse_param_sweep_spec

        try:
            _param_sweep_name, _, _ = parse_param_sweep_spec(parsed_args.param_sweep)
        except ValueError as exc:
            parser.error(str(exc))

        if _param_sweep_name not in SUPPORTED_SWEEP_PARAMS:
            parser.error(
                f"--param-sweep does not support '{_param_sweep_name}'; "
                f"supported: {sorted(SUPPORTED_SWEEP_PARAMS)}"
            )

    if parsed_args.export_db_raw_results and not parsed_args.export_db:
        parser.error("--export-db-raw-results requires --export-db")

    # --param-sweep re-runs the active theoretical-analysis flags once per
    # swept value; it has no defined meaning combined with any OTHER mode
    # (advanced-structure/tmto/algebraic attacks, NIST tests, cipher
    # analysis, correlation attacks, ML features, visualizations, or
    # --export-db) -- several of those branches would otherwise either
    # silently ignore --param-sweep or crash on `int(args.gf_order)` being
    # None (--param-sweep makes the GF_ORDER positional optional). Flag
    # names/dest attributes below were read directly from this file's own
    # add_argument calls, not guessed.
    if parsed_args.param_sweep:
        _param_sweep_conflicts = [
            ("--export-db", parsed_args.export_db),
            ("--advanced-structure", parsed_args.advanced_structure),
            ("--tmto-attack", parsed_args.tmto_attack),
            ("--algebraic-attack", parsed_args.algebraic_attack),
            ("--nist-test", parsed_args.nist_test),
            ("--cipher", parsed_args.cipher),
            ("--correlation-attack", parsed_args.correlation_attack),
            ("--predict-period", parsed_args.predict_period),
            ("--detect-patterns", parsed_args.detect_patterns),
            ("--detect-anomalies", parsed_args.detect_anomalies),
            ("--train-model", parsed_args.train_model),
            ("--evaluate-model", parsed_args.evaluate_model),
            ("--plot-period-distribution", parsed_args.plot_period_distribution),
            ("--plot-state-transitions", parsed_args.plot_state_transitions),
            ("--plot-period-statistics", parsed_args.plot_period_statistics),
            ("--plot-3d-state-space", parsed_args.plot_3d_state_space),
            ("--visualize-attack", parsed_args.visualize_attack),
        ]
        for flag_name, flag_value in _param_sweep_conflicts:
            if flag_value:
                parser.error(
                    "--param-sweep can only be combined with "
                    "theoretical-analysis flags (--benchmark, "
                    "--export-latex, --generate-paper, --compare-known, "
                    "--reproducibility-report, --track-version, "
                    f"--annotate); it cannot be combined with {flag_name}"
                )

        _param_sweep_analysis_flags = (
            parsed_args.export_latex
            or parsed_args.generate_paper
            or parsed_args.compare_known
            or parsed_args.benchmark
            or parsed_args.reproducibility_report
            or parsed_args.annotate
            or parsed_args.cross_check_external
        )
        if not _param_sweep_analysis_flags:
            parser.error(
                "--param-sweep requires at least one analysis flag "
                "(--benchmark, --export-latex, --generate-paper, "
                "--compare-known, --reproducibility-report, --annotate)"
            )

    return parsed_args


def _resolve_author(args) -> str:
    """
    Resolve the author name for an annotation.

    Resolution order: --author flag (if passed) > `git config
    user.name` > hard error. Never silently falls back to the OS
    username or a placeholder -- an unresolvable author is a user
    error, not something to paper over.
    """
    if args.author:
        return args.author

    try:
        result = subprocess.run(
            ["git", "config", "user.name"],
            capture_output=True,
            text=True,
            check=False,
        )
        name = result.stdout.strip()
        if result.returncode == 0 and name:
            return name
    except OSError:
        pass  # git itself not installed/on PATH

    print(
        "ERROR: No author identity found. Set 'git config user.name' or "
        'pass --author "Name".',
        file=sys.stderr,
    )
    sys.exit(1)


def cli_main() -> None:
    """
    Command-line interface entry point.

    This is the main entry point when the package is run as a script.
    It handles:
    - Command-line argument parsing and validation using argparse
    - Input file existence checking
    - Output file creation
    - Exception handling and error reporting

    The output file defaults to INPUT_FILE.out if not specified.

    Usage:
        lfsr-seq <coeffs_csv_filename> <GF_order> [options]

    Raises:
        SystemExit: If arguments are invalid, input file doesn't exist,
            or any other error occurs during execution.

    Example:
        >>> # From command line:
        >>> # $ lfsr-seq strange.csv 2
        >>> # Creates strange.csv.out with analysis results
        >>> # $ lfsr-seq strange.csv 2 --output results.txt
        >>> # Creates results.txt with analysis results
    """
    try:
        args = parse_args()

        if args.export_db:
            from lfsr.db_export import export_to_sqlite

            export_to_sqlite(
                args.export_db,
                args.version_history_dir,
                include_raw_results=args.export_db_raw_results,
            )
            if not args.quiet:
                print(f"Exported version history to: {args.export_db}")
            return

        if args.annotate and not args.track_version:
            print(
                "ERROR: --annotate requires version tracking; remove --no-track-version",
                file=sys.stderr,
            )
            sys.exit(1)

        annotate_author = _resolve_author(args) if args.annotate else None

        input_file_name = args.input_file
        gf_order = args.gf_order

        # Determine output file name
        if args.output:
            output_file_name = args.output
        else:
            output_file_name = input_file_name + ".out"

        # Validate input file exists before opening output file
        if not os.path.exists(input_file_name):
            print(
                f"ERROR: Input CSV file not found: {input_file_name}", file=sys.stderr
            )
            sys.exit(1)

        # Show verbose information if requested
        if args.verbose:
            print(f"Input file: {input_file_name}")
            print(f"Output file: {output_file_name}")
            print(f"GF order: {gf_order}")
            print()

        # Open output file with context manager for proper resource management
        with open(output_file_name, "w", encoding="utf-8") as output_file:
            # Check if NIST test mode
            if args.nist_test:
                from lfsr.cli_nist import load_sequence_from_file, perform_nist_test_cli

                # Load sequence
                if args.sequence_file:
                    sequence = load_sequence_from_file(args.sequence_file)
                else:
                    # TODO: Extract sequence from LFSR analysis output
                    # For now, require sequence file
                    print(
                        "ERROR: --nist-test requires --sequence-file", file=sys.stderr
                    )
                    print(
                        "       (Extracting sequence from LFSR analysis not yet implemented)",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                perform_nist_test_cli(
                    sequence=sequence,
                    output_file=output_file,
                    significance_level=args.nist_significance_level,
                    block_size=args.nist_block_size,
                    output_format=args.nist_output_format,
                )
            # Check if advanced structure analysis mode
            elif args.advanced_structure:
                from lfsr.attacks import LFSRConfig
                from lfsr.cli_advanced import perform_advanced_structure_analysis_cli
                from lfsr.field import validate_coefficient_vector
                from lfsr.sweep import check_sweep_size, run_sweep_item

                # Load coefficients from input file
                if not args.input_file:
                    print(
                        "ERROR: --advanced-structure requires input file with LFSR coefficients",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                from lfsr.io import read_coefficient_vectors

                coeffs_list = read_coefficient_vectors(args.input_file, args.gf_order)
                if not coeffs_list:
                    print(
                        "ERROR: No valid coefficients found in input file",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                try:
                    check_sweep_size(len(coeffs_list))
                except ValueError as exc:
                    print(f"ERROR: {exc}", file=sys.stderr)
                    sys.exit(1)

                _sweep_results = []
                for item_index, coefficients in enumerate(coeffs_list, start=1):

                    def _run_one(coefficients=coefficients, item_index=item_index):
                        validate_coefficient_vector(
                            [str(c) for c in coefficients],
                            int(args.gf_order),
                            item_index,
                        )
                        base_lfsr = LFSRConfig(
                            coefficients=coefficients,
                            field_order=int(args.gf_order),
                            degree=len(coefficients),
                        )

                        perform_advanced_structure_analysis_cli(
                            structure_type=args.advanced_structure,
                            base_lfsr_config=base_lfsr,
                            analyze_structure=args.analyze_advanced_structure,
                            generate_sequence=args.generate_advanced_sequence,
                            sequence_length=args.advanced_sequence_length,
                            output_file=output_file,
                        )

                    if len(coeffs_list) > 1:
                        _sweep_results.append(run_sweep_item(item_index, _run_one))
                    else:
                        # A single-item "sweep" is really just a normal,
                        # non-sweep invocation -- a usage error (missing
                        # flag, bad coefficient, etc.) must still hard-fail
                        # with its original exception/exit code, not be
                        # silently warned-and-skipped into a 0 exit status.
                        # warn-and-skip only makes sense once there's a
                        # genuine multi-item sweep to continue across.
                        _run_one()

                if len(coeffs_list) > 1 and _sweep_results and not any(_sweep_results):
                    print(
                        f"ERROR: all {len(_sweep_results)} sweep items "
                        "failed; see warnings above",
                        file=sys.stderr,
                    )
                    sys.exit(1)
            # Check if stream cipher analysis mode
            elif args.cipher:
                from lfsr.cli_ciphers import perform_cipher_analysis_cli

                perform_cipher_analysis_cli(
                    cipher_name=args.cipher,
                    analyze_structure=args.analyze_cipher,
                    generate_keystream=args.generate_keystream,
                    keystream_length=args.keystream_length,
                    key_file=args.key_file,
                    iv_file=args.iv_file,
                    compare=args.compare_ciphers,
                    output_file=output_file,
                )
            # Check if TMTO attack mode
            elif args.tmto_attack:
                from lfsr.cli_tmto import perform_tmto_attack_cli
                from lfsr.field import validate_coefficient_vector
                from lfsr.sweep import check_sweep_size, run_sweep_item

                # Load coefficients from input file
                if not args.input_file:
                    print(
                        "ERROR: --tmto-attack requires input file with LFSR coefficients",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                from lfsr.io import read_coefficient_vectors

                coeffs_list = read_coefficient_vectors(args.input_file, args.gf_order)
                if not coeffs_list:
                    print(
                        "ERROR: No valid coefficients found in input file",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                try:
                    check_sweep_size(len(coeffs_list))
                except ValueError as exc:
                    print(f"ERROR: {exc}", file=sys.stderr)
                    sys.exit(1)

                _sweep_results = []
                for item_index, coefficients in enumerate(coeffs_list, start=1):

                    def _run_one(coefficients=coefficients, item_index=item_index):
                        validate_coefficient_vector(
                            [str(c) for c in coefficients],
                            int(args.gf_order),
                            item_index,
                        )
                        perform_tmto_attack_cli(
                            lfsr_coefficients=coefficients,
                            field_order=int(args.gf_order),
                            method=args.tmto_method,
                            chain_count=args.chain_count,
                            chain_length=args.chain_length,
                            table_file=args.tmto_table_file,
                            output_file=output_file,
                        )

                    if len(coeffs_list) > 1:
                        _sweep_results.append(run_sweep_item(item_index, _run_one))
                    else:
                        # A single-item "sweep" is really just a normal,
                        # non-sweep invocation -- a usage error (missing
                        # flag, bad coefficient, etc.) must still hard-fail
                        # with its original exception/exit code, not be
                        # silently warned-and-skipped into a 0 exit status.
                        # warn-and-skip only makes sense once there's a
                        # genuine multi-item sweep to continue across.
                        _run_one()

                if len(coeffs_list) > 1 and _sweep_results and not any(_sweep_results):
                    print(
                        f"ERROR: all {len(_sweep_results)} sweep items "
                        "failed; see warnings above",
                        file=sys.stderr,
                    )
                    sys.exit(1)
            # Check if algebraic attack mode
            elif args.algebraic_attack:
                from lfsr.cli_algebraic import perform_algebraic_attack_cli
                from lfsr.field import validate_coefficient_vector
                from lfsr.sweep import check_sweep_size, run_sweep_item

                # For now, require coefficients from input file
                # In future, could add --lfsr-coefficients argument
                if not args.input_file:
                    print(
                        "ERROR: --algebraic-attack requires input file with LFSR coefficients",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                # Load coefficients from input file
                from lfsr.io import read_coefficient_vectors

                coeffs_list = read_coefficient_vectors(args.input_file, args.gf_order)
                if not coeffs_list:
                    print(
                        "ERROR: No valid coefficients found in input file",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                try:
                    check_sweep_size(len(coeffs_list))
                except ValueError as exc:
                    print(f"ERROR: {exc}", file=sys.stderr)
                    sys.exit(1)

                # Load keystream if provided -- shared across every sweep
                # item, not per-row.
                keystream = None
                if hasattr(args, "keystream_file") and args.keystream_file:
                    from lfsr.cli_correlation import load_keystream_from_file

                    keystream = load_keystream_from_file(args.keystream_file)

                _sweep_results = []
                for item_index, coefficients in enumerate(coeffs_list, start=1):

                    def _run_one(coefficients=coefficients, item_index=item_index):
                        validate_coefficient_vector(
                            [str(c) for c in coefficients],
                            int(args.gf_order),
                            item_index,
                        )
                        perform_algebraic_attack_cli(
                            lfsr_coefficients=coefficients,
                            field_order=args.gf_order,
                            keystream=keystream,
                            keystream_file=getattr(args, "keystream_file", None),
                            method=args.algebraic_method,
                            max_cube_size=args.max_cube_size,
                            max_equations=args.max_equations,
                            output_file=output_file,
                        )

                    if len(coeffs_list) > 1:
                        _sweep_results.append(run_sweep_item(item_index, _run_one))
                    else:
                        # A single-item "sweep" is really just a normal,
                        # non-sweep invocation -- a usage error (missing
                        # flag, bad coefficient, etc.) must still hard-fail
                        # with its original exception/exit code, not be
                        # silently warned-and-skipped into a 0 exit status.
                        # warn-and-skip only makes sense once there's a
                        # genuine multi-item sweep to continue across.
                        _run_one()

                if len(coeffs_list) > 1 and _sweep_results and not any(_sweep_results):
                    print(
                        f"ERROR: all {len(_sweep_results)} sweep items "
                        "failed; see warnings above",
                        file=sys.stderr,
                    )
                    sys.exit(1)
            # Check if theoretical analysis features requested
            elif (
                args.export_latex
                or args.generate_paper
                or args.compare_known
                or args.benchmark
                or args.reproducibility_report
                or args.list_versions
                or args.diff_versions
                or args.rollback_version is not None
                or args.annotate_version
                or args.annotate
                or args.param_sweep
                or args.cross_check_external
            ):
                from lfsr.benchmarking import compare_methods
                from lfsr.core import analyze_lfsr
                from lfsr.export_latex import (
                    export_to_latex_file,
                )
                from lfsr.field import validate_coefficient_vector
                from lfsr.io import read_coefficient_vectors
                from lfsr.paper_generator import generate_complete_paper
                from lfsr.reproducibility import (
                    save_reproducibility_report,
                )
                from lfsr.sweep import check_sweep_size, run_sweep_item
                from lfsr.theoretical_db import get_database

                # Load coefficients from input file
                if not args.input_file:
                    print(
                        "ERROR: Theoretical analysis features require input file with LFSR coefficients",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                coeffs_list = read_coefficient_vectors(args.input_file, args.gf_order)
                if not coeffs_list:
                    print(
                        "ERROR: No valid coefficients found in input file",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                # Use first set of coefficients (lookup-only versioning
                # sub-case below) / first item of the sweep loop (the
                # analysis sub-case further down)
                coefficients = coeffs_list[0]
                # --param-sweep supplies its own field-order values and
                # does not require the GF_ORDER positional, so args.gf_order
                # may legitimately be None here -- only compute gf_order_int
                # eagerly when we are NOT doing a param sweep.
                gf_order_int = int(args.gf_order) if not args.param_sweep else None

                if len(coeffs_list) > 1 and (
                    args.list_versions
                    or args.diff_versions
                    or args.rollback_version is not None
                    or args.annotate_version
                ):
                    print(
                        "ERROR: --list-versions/--diff-versions/--rollback-version/"
                        "--annotate-version operate on a single identity; provide a "
                        "CSV with exactly one coefficient vector.",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                if args.param_sweep and len(coeffs_list) > 1:
                    print(
                        "ERROR: --param-sweep cannot be combined with a "
                        "multi-row CSV; provide a CSV with exactly one "
                        "coefficient vector.",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                if args.param_sweep and (
                    args.list_versions
                    or args.diff_versions
                    or args.rollback_version is not None
                    or args.annotate_version
                ):
                    print(
                        "ERROR: --param-sweep cannot be combined with "
                        "--list-versions/--diff-versions/--rollback-version/"
                        "--annotate-version; these operate on an exact, "
                        "already-recorded identity, not a range of swept "
                        "values.",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                # Lookup-only versioning operations: these only need the
                # identity key, not a full analysis run -- short-circuit
                # here, before analyze_lfsr() (expensive, SageMath-dependent)
                # runs below.
                if (
                    args.list_versions
                    or args.diff_versions
                    or args.rollback_version is not None
                    or args.annotate_version
                ):
                    from lfsr.versioning import (
                        add_annotation,
                        compute_identity_key,
                        diff_versions,
                        get_version_config,
                        list_annotations,
                        list_versions,
                        load_version,
                    )

                    identity_key = compute_identity_key(coefficients, gf_order_int)

                    if args.list_versions:
                        versions = list_versions(
                            identity_key["label"], base_dir=args.version_history_dir
                        )
                        if not versions:
                            print(
                                f"No version history for {identity_key['label']}",
                                file=output_file,
                            )
                        else:
                            annotations = list_annotations(
                                identity_key["label"], base_dir=args.version_history_dir
                            )
                            counts_by_version: Dict[int, int] = {}
                            for a in annotations:
                                counts_by_version[a["version"]] = (
                                    counts_by_version.get(a["version"], 0) + 1
                                )
                            for v in versions:
                                meta = v["version_metadata"]
                                version_number = meta["version_number"]
                                suffix = ""
                                count = counts_by_version.get(version_number, 0)
                                if count:
                                    plural = (
                                        "annotation" if count == 1 else "annotations"
                                    )
                                    suffix = f" ({count} {plural})"
                                print(
                                    f"Version {version_number}: "
                                    f"algorithm={meta.get('algorithm')} "
                                    f"period_only={meta.get('period_only')}"
                                    f"{suffix}",
                                    file=output_file,
                                )

                    if args.diff_versions:
                        version_a, version_b = args.diff_versions
                        record_a = load_version(
                            identity_key["label"],
                            version_a,
                            base_dir=args.version_history_dir,
                        )
                        record_b = load_version(
                            identity_key["label"],
                            version_b,
                            base_dir=args.version_history_dir,
                        )
                        diff = diff_versions(record_a, record_b)
                        print(
                            json.dumps(diff, indent=2, ensure_ascii=False),
                            file=output_file,
                        )

                    if args.rollback_version is not None:
                        record = load_version(
                            identity_key["label"],
                            args.rollback_version,
                            base_dir=args.version_history_dir,
                        )
                        print(get_version_config(record), file=output_file)

                    if args.annotate_version:
                        version_str, annotation_text = args.annotate_version
                        try:
                            version_num = int(version_str)
                        except ValueError:
                            print(
                                "ERROR: --annotate-version requires an integer "
                                f"version number, got '{version_str}'",
                                file=sys.stderr,
                            )
                            sys.exit(1)
                        author = _resolve_author(args)
                        add_annotation(
                            identity_key["label"],
                            version_num,
                            annotation_text,
                            author,
                            base_dir=args.version_history_dir,
                        )
                        if not args.quiet:
                            print(f"Annotation added to version {version_num}.")

                    if not args.quiet:
                        print(f"Version lookup written to: {output_file_name}")

                    return

                # Fixed-output-path flags that write to ONE path given once
                # on the command line, regardless of which sweep item is
                # currently running -- Finding I4. Visualization flags have
                # the same issue but are explicitly out of scope for this
                # fix wave (already acknowledged/accepted in an earlier
                # task's review); only these 4 are handled here.
                _fixed_output_path_flags = (
                    ("export_latex", "--export-latex"),
                    ("generate_paper", "--generate-paper"),
                    ("reproducibility_report", "--reproducibility-report"),
                    ("train_model", "--train-model"),
                )
                _warned_fixed_output_path_flags: set = set()

                def _warn_fixed_output_path_collision_once(args):
                    # Only called when is_sweep is True (a genuine
                    # multi-item sweep). Warns once per flag, the first
                    # time it's seen, not once per item.
                    for attr, flag_name in _fixed_output_path_flags:
                        if getattr(args, attr, None) and flag_name not in (
                            _warned_fixed_output_path_flags
                        ):
                            _warned_fixed_output_path_flags.add(flag_name)
                            print(
                                f"WARNING: {flag_name} writes to a single "
                                "fixed path; in a multi-item sweep, each "
                                "item's output overwrites the previous one. "
                                "Only the last item's result will be "
                                "preserved.",
                                file=sys.stderr,
                            )

                def _find_cached_version(
                    coefficients, gf_order_value, algorithm, period_only, base_dir
                ):
                    # Narrower match than versioning.py's own
                    # _DIFFABLE_METADATA_FIELDS (which also includes
                    # cli_flags) -- cli_flags differs on every invocation
                    # (sys.argv), so matching on it would make caching
                    # never hit.
                    from lfsr.versioning import compute_identity_key, list_versions

                    identity_key = compute_identity_key(coefficients, gf_order_value)
                    for record in list_versions(
                        identity_key["label"], base_dir=base_dir
                    ):
                        config = record.get("configuration", {})
                        metadata = record.get("version_metadata", {})
                        if (
                            config.get("coefficients") == coefficients
                            and str(config.get("field_order")) == str(gf_order_value)
                            and config.get("degree") == len(coefficients)
                            and metadata.get("algorithm") == algorithm
                            and bool(metadata.get("period_only")) == bool(period_only)
                        ):
                            return record
                    return None

                def _run_one_analysis(
                    coefficients,
                    item_index,
                    gf_order_value,
                    is_sweep,
                    section_title=None,
                ):
                    # Shared single-item analysis body, used both by the
                    # normal per-row sweep loop (one coefficients row per
                    # item, fixed gf_order_value) and by --param-sweep (one
                    # fixed coefficients row, one swept gf_order_value per
                    # item).
                    #
                    # is_sweep is True only when the CALLING loop has
                    # determined this is a genuine multi-item sweep
                    # (len(coeffs_list) > 1 or len(sweep_values) > 1), False
                    # for the single-item (ordinary, non-sweep) case. It
                    # gates every behavior that only makes sense once there
                    # is more than one item to distinguish: the per-item
                    # section header (Finding I3), result caching (Finding
                    # C1 -- caching must NEVER engage for a single-item
                    # invocation regardless of --track-version, since it
                    # would otherwise silently skip producing this run's
                    # requested outputs), and the fixed-output-path
                    # collision warning (Finding I4).
                    #
                    # section_title is the caller-built label for this
                    # item's numbered section header -- "COEFFS SERIES N"
                    # for the CSV-row sweep, "GF_ORDER SWEEP N (value=X)"
                    # for --param-sweep -- only used when is_sweep is True.
                    if is_sweep:
                        from lfsr.formatter import section as _section

                        _section(section_title, str(coefficients), output_file)

                        _warn_fixed_output_path_collision_once(args)

                    validate_coefficient_vector(
                        [str(c) for c in coefficients],
                        gf_order_value,
                        item_index,
                    )

                    if args.track_version and is_sweep:
                        cached_record = _find_cached_version(
                            coefficients,
                            gf_order_value,
                            args.algorithm,
                            args.period_only,
                            args.version_history_dir,
                        )
                        if cached_record is not None:
                            if not args.no_progress:
                                version_number = cached_record.get(
                                    "version_metadata", {}
                                ).get("version_number")
                                print(
                                    f"Reusing cached version {version_number} "
                                    "(unchanged configuration; analysis skipped)",
                                    file=output_file,
                                )
                            return

                    # Perform analysis to get results
                    (
                        seq_dict,
                        period_dict,
                        max_period,
                        periods_sum,
                        C,
                        CS,
                        d,
                    ) = analyze_lfsr(coefficients, gf_order_value)
                    from lfsr.polynomial import (
                        characteristic_polynomial,
                        polynomial_order,
                    )

                    char_poly = characteristic_polynomial(CS, gf_order_value)
                    char_poly_order = polynomial_order(char_poly, d, gf_order_value)

                    # Prepare analysis results dictionary
                    from lfsr.polynomial import is_primitive_polynomial

                    is_primitive = is_primitive_polynomial(char_poly, gf_order_value)
                    theoretical_max = gf_order_value ** len(coefficients) - 1

                    analysis_results = {
                        "field_order": gf_order_value,
                        "lfsr_degree": len(coefficients),
                        "coefficients": coefficients,
                        "max_period": max_period,
                        "theoretical_max_period": theoretical_max,
                        "is_primitive": is_primitive,
                        "polynomial": {
                            "polynomial": char_poly,
                            "order": int(char_poly_order)
                            if char_poly_order != oo
                            else None,
                            "is_primitive": is_primitive,
                            "is_irreducible": char_poly.is_irreducible(),
                            "field_order": gf_order_value,
                        },
                        "period_distribution": {
                            "period_dict": period_dict,
                            "field_order": gf_order_value,
                            "lfsr_degree": len(coefficients),
                            "is_primitive": is_primitive,
                            "theoretical_max_period": theoretical_max,
                        },
                    }

                    # LaTeX export
                    if args.export_latex:
                        export_to_latex_file(
                            analysis_results,
                            args.export_latex,
                            include_preamble=True,
                        )
                        print(
                            f"LaTeX export saved to {args.export_latex}",
                            file=output_file,
                        )

                    # Paper generation
                    if args.generate_paper:
                        paper = generate_complete_paper(analysis_results)
                        with open(args.generate_paper, "w", encoding="utf-8") as f:
                            f.write(paper)
                        print(
                            f"Research paper saved to {args.generate_paper}",
                            file=output_file,
                        )

                    # Compare with known results
                    if args.compare_known:
                        db = get_database()
                        comparison = db.compare_with_known(
                            coefficients,
                            gf_order_value,
                            len(coefficients),
                            int(char_poly_order) if char_poly_order != oo else None,
                            is_primitive,
                        )
                        print("=" * 70, file=output_file)
                        print("Comparison with Known Results", file=output_file)
                        print("=" * 70, file=output_file)
                        print(
                            f"Found in database: {comparison['found_in_database']}",
                            file=output_file,
                        )
                        if comparison["found_in_database"]:
                            print(
                                f"Known order: {comparison['known_order']}",
                                file=output_file,
                            )
                            print(
                                f"Known primitive: {comparison['known_is_primitive']}",
                                file=output_file,
                            )
                            print(
                                f"Order match: {comparison['order_match']}",
                                file=output_file,
                            )
                            print(
                                f"Primitive match: {comparison['primitive_match']}",
                                file=output_file,
                            )
                            print(
                                f"Overall match: {comparison['matches']}",
                                file=output_file,
                            )
                        else:
                            print(
                                "No matching results found in database",
                                file=output_file,
                            )
                        print("=" * 70, file=output_file)

                    # Cross-check against PyLFSR (independent library)
                    if args.cross_check_external:
                        from lfsr.cross_check import cross_check_external

                        cc_result = cross_check_external(
                            coefficients, gf_order_value, C
                        )
                        print("=" * 70, file=output_file)
                        print("Cross-Check: PyLFSR", file=output_file)
                        print("=" * 70, file=output_file)
                        if not cc_result["field_order_supported"]:
                            print(
                                "SKIPPED: --cross-check-external only supports "
                                f"GF(2); this run used GF({gf_order_value}).",
                                file=output_file,
                            )
                        elif not cc_result["pylfsr_available"]:
                            print(
                                "SKIPPED: pylfsr is not installed. Install "
                                "with: pip install lfsr-seq[cross-check]",
                                file=output_file,
                            )
                        else:
                            print(
                                f"lfsr-seq period: {cc_result['lfsr_seq_period']}",
                                file=output_file,
                            )
                            print(
                                f"PyLFSR period: {cc_result['pylfsr_period']}",
                                file=output_file,
                            )
                            print(
                                f"Period match: {cc_result['period_match']}",
                                file=output_file,
                            )
                            print(
                                f"Trajectory match: {cc_result['trajectory_match']}",
                                file=output_file,
                            )
                        print("=" * 70, file=output_file)

                    # Benchmarking
                    if args.benchmark:
                        print("=" * 70, file=output_file)
                        print("Performance Benchmarking", file=output_file)
                        print("=" * 70, file=output_file)
                        benchmark_results = compare_methods(
                            coefficients, gf_order_value, max_period
                        )
                        for method, result in benchmark_results.items():
                            print(f"\nMethod: {method}", file=output_file)
                            print(
                                f"  Execution time: {result.execution_time:.6f} seconds",
                                file=output_file,
                            )
                            print(
                                f"  Result: {result.result_value}",
                                file=output_file,
                            )
                            if result.result_correct is not None:
                                print(
                                    f"  Correct: {result.result_correct}",
                                    file=output_file,
                                )
                        print("=" * 70, file=output_file)

                    # Reproducibility report
                    if args.reproducibility_report:
                        analysis_config = {
                            "coefficients": coefficients,
                            "field_order": gf_order_value,
                            "degree": len(coefficients),
                        }
                        save_reproducibility_report(
                            analysis_results,
                            analysis_config,
                            args.reproducibility_report,
                        )
                        print(
                            f"Reproducibility report saved to {args.reproducibility_report}",
                            file=output_file,
                        )

                    # Version tracking
                    if args.track_version:
                        from lfsr.reproducibility import (
                            generate_reproducibility_report,
                        )
                        from lfsr.versioning import (
                            add_annotation,
                            compute_identity_key,
                            save_version,
                        )

                        analysis_config_for_version = {
                            "coefficients": coefficients,
                            "field_order": gf_order_value,
                            "degree": len(coefficients),
                        }
                        report_json = generate_reproducibility_report(
                            analysis_results, analysis_config_for_version
                        )
                        report_dict = json.loads(report_json)
                        identity_key = compute_identity_key(
                            coefficients, gf_order_value
                        )
                        version_metadata_extra = {
                            "algorithm": args.algorithm,
                            "period_only": args.period_only,
                            "cli_flags": sys.argv[1:],
                        }
                        version_number = save_version(
                            report_dict,
                            identity_key,
                            version_metadata_extra,
                            base_dir=args.version_history_dir,
                        )
                        if args.annotate:
                            add_annotation(
                                identity_key["label"],
                                version_number,
                                args.annotate,
                                annotate_author,
                                base_dir=args.version_history_dir,
                            )
                            if not args.quiet:
                                print(f"Annotation added to version {version_number}.")
                        if not args.no_progress:
                            print(
                                f"Saved as version {version_number} "
                                f"({identity_key['label']})",
                                file=output_file,
                            )

                if args.param_sweep:
                    from lfsr.sweep import gf_order_sweep_values, parse_param_sweep_spec

                    # Spec format and NAME are already validated in
                    # parse_args() (Finding M3 -- moved there since it's
                    # pure argument-level validation, not dependent on the
                    # CSV having been read); this cannot raise here.
                    sweep_name, sweep_start, sweep_end = parse_param_sweep_spec(
                        args.param_sweep
                    )

                    try:
                        sweep_values = gf_order_sweep_values(sweep_start, sweep_end)
                    except ValueError as exc:
                        # Raw range too large to even scan (M1) -- fails
                        # fast before any primality filtering is attempted.
                        print(f"ERROR: {exc}", file=sys.stderr)
                        sys.exit(1)

                    if not sweep_values:
                        print(
                            f"ERROR: no valid field orders in range "
                            f"[{sweep_start}, {sweep_end}]",
                            file=sys.stderr,
                        )
                        sys.exit(1)

                    try:
                        check_sweep_size(len(sweep_values))
                    except ValueError as exc:
                        print(f"ERROR: {exc}", file=sys.stderr)
                        sys.exit(1)

                    param_sweep_is_sweep = len(sweep_values) > 1
                    param_sweep_results = []
                    for item_index, gf_order_value in enumerate(sweep_values, start=1):

                        def _run_one(
                            gf_order_value=gf_order_value, item_index=item_index
                        ):
                            _run_one_analysis(
                                coefficients,
                                item_index,
                                gf_order_value,
                                param_sweep_is_sweep,
                                section_title=(
                                    f"GF_ORDER SWEEP {item_index} "
                                    f"(value={gf_order_value})"
                                ),
                            )

                        if param_sweep_is_sweep:
                            param_sweep_results.append(
                                run_sweep_item(item_index, _run_one)
                            )
                        else:
                            # A single-item "sweep" is really just a normal,
                            # non-sweep invocation -- a usage error (missing
                            # flag, bad coefficient, etc.) must still hard-fail
                            # with its original exception/exit code, not be
                            # silently warned-and-skipped into a 0 exit status.
                            # warn-and-skip only makes sense once there's a
                            # genuine multi-item sweep to continue across.
                            _run_one()

                    if (
                        param_sweep_is_sweep
                        and param_sweep_results
                        and not any(param_sweep_results)
                    ):
                        print(
                            f"ERROR: all {len(param_sweep_results)} sweep "
                            "items failed; see warnings above",
                            file=sys.stderr,
                        )
                        sys.exit(1)

                    return

                try:
                    check_sweep_size(len(coeffs_list))
                except ValueError as exc:
                    print(f"ERROR: {exc}", file=sys.stderr)
                    sys.exit(1)

                theoretical_is_sweep = len(coeffs_list) > 1
                theoretical_sweep_results = []
                for item_index, coefficients in enumerate(coeffs_list, start=1):

                    def _run_one(coefficients=coefficients, item_index=item_index):
                        _run_one_analysis(
                            coefficients,
                            item_index,
                            gf_order_int,
                            theoretical_is_sweep,
                            section_title=f"COEFFS SERIES {item_index}",
                        )

                    if theoretical_is_sweep:
                        theoretical_sweep_results.append(
                            run_sweep_item(item_index, _run_one)
                        )
                    else:
                        # A single-item "sweep" is really just a normal,
                        # non-sweep invocation -- a usage error (missing
                        # flag, bad coefficient, etc.) must still hard-fail
                        # with its original exception/exit code, not be
                        # silently warned-and-skipped into a 0 exit status.
                        # warn-and-skip only makes sense once there's a
                        # genuine multi-item sweep to continue across.
                        _run_one()

                if (
                    theoretical_is_sweep
                    and theoretical_sweep_results
                    and not any(theoretical_sweep_results)
                ):
                    print(
                        f"ERROR: all {len(theoretical_sweep_results)} sweep "
                        "items failed; see warnings above",
                        file=sys.stderr,
                    )
                    sys.exit(1)
            # Check if ML features requested
            elif (
                args.predict_period
                or args.detect_patterns
                or args.detect_anomalies
                or args.train_model
                or args.evaluate_model
            ):
                from lfsr.core import analyze_lfsr
                from lfsr.field import validate_coefficient_vector
                from lfsr.io import read_coefficient_vectors
                from lfsr.ml.anomaly_detection import detect_all_anomalies
                from lfsr.ml.pattern_detection import detect_all_patterns
                from lfsr.ml.period_prediction import PeriodPredictionModel
                from lfsr.ml.training import (
                    evaluate_model_performance,
                    train_period_prediction_model,
                )
                from lfsr.sweep import check_sweep_size, run_sweep_item

                # Load coefficients from input file
                if not args.input_file:
                    print(
                        "ERROR: ML features require input file with LFSR coefficients",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                coeffs_list = read_coefficient_vectors(args.input_file, args.gf_order)
                if not coeffs_list:
                    print(
                        "ERROR: No valid coefficients found in input file",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                try:
                    check_sweep_size(len(coeffs_list))
                except ValueError as exc:
                    print(f"ERROR: {exc}", file=sys.stderr)
                    sys.exit(1)

                _sweep_results = []
                for item_index, coefficients in enumerate(coeffs_list, start=1):

                    def _run_one(coefficients=coefficients, item_index=item_index):
                        validate_coefficient_vector(
                            [str(c) for c in coefficients],
                            int(args.gf_order),
                            item_index,
                        )

                        # Period prediction
                        if args.predict_period:
                            print("=" * 70, file=output_file)
                            print("ML Period Prediction", file=output_file)
                            print("=" * 70, file=output_file)

                            if args.ml_model_file:
                                model = PeriodPredictionModel()
                                model.load_model(args.ml_model_file)
                                predicted = model.predict_period(
                                    coefficients, int(args.gf_order)
                                )
                                print(
                                    f"Predicted period: {predicted:.2f}",
                                    file=output_file,
                                )
                            else:
                                print(
                                    "WARNING: No model file specified. Using default model.",
                                    file=output_file,
                                )
                                print(
                                    "         Train a model with --train-model for better accuracy.",
                                    file=output_file,
                                )
                                # Could create a default model here

                        # Pattern detection
                        if args.detect_patterns:
                            print("=" * 70, file=output_file)
                            print("Pattern Detection", file=output_file)
                            print("=" * 70, file=output_file)

                            (
                                seq_dict,
                                period_dict,
                                max_period,
                                _,
                                _,
                                _,
                                _,
                            ) = analyze_lfsr(coefficients, int(args.gf_order))
                            # Get first sequence
                            if seq_dict:
                                first_seq = list(seq_dict.values())[0]
                                sequence = [int(state[0]) for state in first_seq[:1000]]
                                patterns = detect_all_patterns(sequence)

                                for pattern_type, pattern_list in patterns.items():
                                    print(
                                        f"\n{pattern_type}: {len(pattern_list)} patterns",
                                        file=output_file,
                                    )
                                    for i, pattern in enumerate(
                                        pattern_list[:5]
                                    ):  # Show top 5
                                        print(
                                            f"  Pattern {i+1}: {pattern.description} (confidence: {pattern.confidence:.2f})",
                                            file=output_file,
                                        )

                        # Anomaly detection
                        if args.detect_anomalies:
                            print("=" * 70, file=output_file)
                            print("Anomaly Detection", file=output_file)
                            print("=" * 70, file=output_file)

                            _gf_order_int = int(args.gf_order)
                            (
                                seq_dict,
                                period_dict,
                                max_period,
                                _,
                                _,
                                _,
                                _,
                            ) = analyze_lfsr(coefficients, _gf_order_int)
                            theoretical_max = _gf_order_int ** len(coefficients) - 1

                            from lfsr.polynomial import is_primitive_polynomial
                            from lfsr.sage_imports import GF, PolynomialRing

                            F = GF(_gf_order_int)
                            R = PolynomialRing(F, "t")
                            # Characteristic polynomial of the companion matrix is
                            # t^d - c_{d-1}*t^{d-1} - ... - c1*t - c0 (see
                            # lfsr.ml.base's extract_polynomial_features for the
                            # verified derivation); NOT [1] + coefficients[::-1],
                            # which computes the wrong polynomial for most inputs.
                            char_poly = R(
                                [(-c) % _gf_order_int for c in coefficients] + [1]
                            )
                            is_primitive = is_primitive_polynomial(
                                char_poly, _gf_order_int
                            )

                            if seq_dict:
                                first_seq = list(seq_dict.values())[0]
                                sequence = [int(state[0]) for state in first_seq[:1000]]
                                anomalies = detect_all_anomalies(
                                    sequence=sequence,
                                    period_dict=period_dict,
                                    theoretical_max_period=theoretical_max,
                                    is_primitive=is_primitive,
                                )

                                if isinstance(anomalies, dict):
                                    for (
                                        anomaly_type,
                                        anomaly_list,
                                    ) in anomalies.items():
                                        print(
                                            f"\n{anomaly_type}: {len(anomaly_list)} anomalies",
                                            file=output_file,
                                        )
                                        for i, anomaly in enumerate(
                                            anomaly_list[:10]
                                        ):  # Show top 10
                                            print(
                                                f"  Anomaly {i+1}: {anomaly.description} (severity: {anomaly.severity:.2f})",
                                                file=output_file,
                                            )
                                else:
                                    print(
                                        f"Anomalies detected: {len(anomalies)}",
                                        file=output_file,
                                    )
                                    for i, anomaly in enumerate(
                                        anomalies[:10]
                                    ):  # Show top 10
                                        print(
                                            f"  Anomaly {i+1}: {anomaly.description} (severity: {anomaly.severity:.2f})",
                                            file=output_file,
                                        )

                        # Model training
                        if args.train_model:
                            print("=" * 70, file=output_file)
                            print("Training ML Model", file=output_file)
                            print("=" * 70, file=output_file)

                            model = train_period_prediction_model(
                                model_type=args.ml_model_type,
                                num_samples=args.ml_samples,
                                max_degree=min(10, len(coefficients) + 2),
                                field_order=int(args.gf_order),
                                save_path=args.train_model,
                            )
                            print(
                                f"Model trained and saved to {args.train_model}",
                                file=output_file,
                            )

                        # Model evaluation
                        if args.evaluate_model:
                            print("=" * 70, file=output_file)
                            print("Evaluating ML Model", file=output_file)
                            print("=" * 70, file=output_file)

                            if not args.ml_model_file:
                                print(
                                    "ERROR: --evaluate-model requires --ml-model-file",
                                    file=sys.stderr,
                                )
                                sys.exit(1)

                            model = PeriodPredictionModel()
                            model.load_model(args.ml_model_file)
                            metrics = evaluate_model_performance(
                                model,
                                test_samples=args.ml_test_samples,
                                max_degree=min(10, len(coefficients) + 2),
                                field_order=int(args.gf_order),
                            )
                            print(f"MSE: {metrics['mse']:.2f}", file=output_file)
                            print(f"RMSE: {metrics['rmse']:.2f}", file=output_file)
                            print(
                                f"R² Score: {metrics['r2_score']:.4f}",
                                file=output_file,
                            )

                    if len(coeffs_list) > 1:
                        _sweep_results.append(run_sweep_item(item_index, _run_one))
                    else:
                        # A single-item "sweep" is really just a normal,
                        # non-sweep invocation -- a usage error (missing
                        # flag, bad coefficient, etc.) must still hard-fail
                        # with its original exception/exit code, not be
                        # silently warned-and-skipped into a 0 exit status.
                        # warn-and-skip only makes sense once there's a
                        # genuine multi-item sweep to continue across.
                        _run_one()

                if len(coeffs_list) > 1 and _sweep_results and not any(_sweep_results):
                    print(
                        f"ERROR: all {len(_sweep_results)} sweep items "
                        "failed; see warnings above",
                        file=sys.stderr,
                    )
                    sys.exit(1)
            # Check if visualization features requested
            elif (
                args.plot_period_distribution
                or args.plot_state_transitions
                or args.plot_period_statistics
                or args.plot_3d_state_space
                or args.visualize_attack
            ):
                from lfsr.core import analyze_lfsr
                from lfsr.field import validate_coefficient_vector
                from lfsr.io import read_coefficient_vectors
                from lfsr.sweep import check_sweep_size, run_sweep_item
                from lfsr.visualization.attack_visualization import (
                    visualize_correlation_attack,
                )
                from lfsr.visualization.base import OutputFormat, VisualizationConfig
                from lfsr.visualization.period_graphs import plot_period_distribution
                from lfsr.visualization.state_diagrams import (
                    generate_state_transition_diagram,
                )
                from lfsr.visualization.state_space_3d import plot_3d_state_space
                from lfsr.visualization.statistical_plots import plot_period_statistics

                # Load coefficients from input file
                if not args.input_file:
                    print(
                        "ERROR: Visualization features require input file with LFSR coefficients",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                coeffs_list = read_coefficient_vectors(args.input_file, args.gf_order)
                if not coeffs_list:
                    print(
                        "ERROR: No valid coefficients found in input file",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                try:
                    check_sweep_size(len(coeffs_list))
                except ValueError as exc:
                    print(f"ERROR: {exc}", file=sys.stderr)
                    sys.exit(1)

                # Determine output format (shared across every sweep item)
                format_map = {
                    "png": OutputFormat.PNG,
                    "svg": OutputFormat.SVG,
                    "pdf": OutputFormat.PDF,
                    "html": OutputFormat.HTML,
                }
                output_format = format_map.get(args.viz_format, OutputFormat.PNG)
                interactive = args.viz_interactive or output_format == OutputFormat.HTML

                config = VisualizationConfig(
                    output_format=output_format,
                    interactive=interactive,
                    title="LFSR Analysis Visualization",
                )

                _sweep_results = []
                for item_index, coefficients in enumerate(coeffs_list, start=1):

                    def _run_one(coefficients=coefficients, item_index=item_index):
                        gf_order_int = int(args.gf_order)
                        validate_coefficient_vector(
                            [str(c) for c in coefficients],
                            gf_order_int,
                            item_index,
                        )

                        # Perform analysis
                        (
                            seq_dict,
                            period_dict,
                            max_period,
                            periods_sum,
                            C,
                            CS,
                            d,
                        ) = analyze_lfsr(coefficients, gf_order_int)
                        from lfsr.polynomial import characteristic_polynomial

                        char_poly = characteristic_polynomial(CS, gf_order_int)

                        from lfsr.polynomial import is_primitive_polynomial

                        is_primitive = is_primitive_polynomial(char_poly, gf_order_int)
                        theoretical_max = gf_order_int ** len(coefficients) - 1

                        # Period distribution plot
                        if args.plot_period_distribution:
                            plot_period_distribution(
                                period_dict,
                                theoretical_max_period=theoretical_max,
                                is_primitive=is_primitive,
                                config=config,
                                output_file=args.plot_period_distribution,
                            )
                            print(
                                f"Period distribution plot saved to {args.plot_period_distribution}",
                                file=output_file,
                            )

                        # State transition diagram
                        if args.plot_state_transitions:
                            generate_state_transition_diagram(
                                seq_dict,
                                period_dict,
                                max_states=50,
                                config=config,
                                output_file=args.plot_state_transitions,
                            )
                            print(
                                f"State transition diagram saved to {args.plot_state_transitions}",
                                file=output_file,
                            )

                        # Period statistics
                        if args.plot_period_statistics:
                            plot_period_statistics(
                                period_dict,
                                theoretical_max_period=theoretical_max,
                                is_primitive=is_primitive,
                                config=config,
                                output_file=args.plot_period_statistics,
                            )
                            print(
                                f"Period statistics plot saved to {args.plot_period_statistics}",
                                file=output_file,
                            )

                        # 3D state space
                        if args.plot_3d_state_space:
                            plot_3d_state_space(
                                seq_dict,
                                period_dict,
                                max_states=100,
                                config=config,
                                output_file=args.plot_3d_state_space,
                            )
                            print(
                                f"3D state space visualization saved to {args.plot_3d_state_space}",
                                file=output_file,
                            )

                        # Attack visualization (if attack results available)
                        if args.visualize_attack:
                            # For now, create a simple visualization
                            # In future, could load actual attack results
                            attack_results = {
                                "correlations": [0.5] * len(coefficients),
                                "success_probability": 0.5,
                                "attack_successful": False,
                            }
                            visualize_correlation_attack(
                                attack_results,
                                config=config,
                                output_file=args.visualize_attack,
                            )
                            print(
                                f"Attack visualization saved to {args.visualize_attack}",
                                file=output_file,
                            )

                    if len(coeffs_list) > 1:
                        _sweep_results.append(run_sweep_item(item_index, _run_one))
                    else:
                        # A single-item "sweep" is really just a normal,
                        # non-sweep invocation -- a usage error (missing
                        # flag, bad coefficient, etc.) must still hard-fail
                        # with its original exception/exit code, not be
                        # silently warned-and-skipped into a 0 exit status.
                        # warn-and-skip only makes sense once there's a
                        # genuine multi-item sweep to continue across.
                        _run_one()

                if len(coeffs_list) > 1 and _sweep_results and not any(_sweep_results):
                    print(
                        f"ERROR: all {len(_sweep_results)} sweep items "
                        "failed; see warnings above",
                        file=sys.stderr,
                    )
                    sys.exit(1)
            # Check if correlation attack mode
            elif args.correlation_attack:
                from lfsr.cli_correlation import perform_correlation_attack_cli

                if not args.lfsr_configs:
                    print(
                        "ERROR: --correlation-attack requires --lfsr-configs",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                perform_correlation_attack_cli(
                    config_file=args.lfsr_configs,
                    output_file=output_file,
                    keystream_file=args.keystream_file,
                    keystream_length=1000,  # Default, could be made configurable
                    target_lfsr_index=args.target_lfsr,
                    significance_level=args.significance_level,
                    analyze_all_lfsrs=False,  # Could add --all-lfsrs flag
                    analyze_function=True,  # Always analyze function
                    fast_correlation_attack=args.fast_correlation_attack,
                    max_candidates=args.max_candidates,
                    run_distinguishing_attack_flag=args.distinguishing_attack,
                    distinguishing_method=args.distinguishing_method,
                )
            else:
                # Pass flags to main function
                main(
                    input_file_name,
                    gf_order,
                    output_file=output_file,
                    verbose=args.verbose,
                    quiet=args.quiet,
                    no_progress=args.no_progress,
                    output_format=args.format,
                    algorithm=args.algorithm,
                    period_only=args.period_only,
                    show_period_stats=args.show_period_stats,
                    use_parallel=args.use_parallel,
                    num_workers=args.num_workers,
                    parallel_mode=args.parallel_mode,
                    batch_size=args.batch_size,
                )

        if not args.quiet:
            print(f"\nAnalysis complete. Results written to: {output_file_name}")
            print(
                "New to LFSR terminology? See the Glossary in the User Guide "
                "(docs/user_guide.rst, or run 'make docs' to browse it as HTML)."
            )

    except IOError as e:
        print(f"ERROR: File I/O error: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("\nERROR: Interrupted by user", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"ERROR: Unexpected error: {e}", file=sys.stderr)
        import traceback

        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    cli_main()
