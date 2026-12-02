# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository layout

This git repository nests the installable Python package under `app/`,
separate from repo-root project meta-files (`README.md`, `LICENSE`,
`dev-docs/`). **All commands below are run from `app/`**, not the
repository root:

```bash
cd app
```

`app/` contains `src/lfsr/` (the package, `src/` layout), `tests/`,
`docs/` (Sphinx source), `scripts/` (dev-tooling invoked by `make`,
not shipped), `pyproject.toml`, `Makefile`, and `bootstrap`.
`dev-docs/` (design docs, plans, and the `profiling/` historical
archive) stays at the true repository root, alongside this file.

## Commands

```bash
make install-dev      # create .venv and install all dev dependencies
make test             # run pytest (90% coverage enforced; fails below threshold)
make test-cov         # run tests with HTML coverage report in htmlcov/
make lint             # ruff check
make format           # black formatting
make format-check     # verify formatting without modifying files
make type-check       # mypy (exits 0 even on errors; mypy stubs absent for sage)
make ci               # lint + format-check + type-check + test (full gate)
make check-env        # verify Python/pip/SageMath environment
make smoke-test       # quick sanity check via scripts/smoke-test.sh
make docs             # build Sphinx HTML docs into docs/_build/html/
./bootstrap --dev     # guided first-time setup: probes the system, then wraps the make targets above
```

Run a single test:
```bash
.venv/bin/python -m pytest tests/test_core.py::test_build_state_update_matrix -v
```

Skip slow tests:
```bash
.venv/bin/python -m pytest -m "not slow" -v
```

## SageMath Dependency

SageMath **must be installed system-wide** (`pacman -S sagemath`). It is not available on PyPI and cannot be pip-installed into `.venv`. The package bridges the gap at runtime: `src/lfsr/sage_imports.py` provides curated imports from specific `sage.*` submodules (instead of `from sage.all import *`) to suppress deprecation warnings. All sage-dependent modules import from `lfsr.sage_imports`. The CLI lazy-discovers SageMath paths by running `sage -c "import sys; print(...)"` if the venv can't find it directly.

In CI, SageMath is installed via conda-forge's full `sage` package (not the minimal `sagelib` package — `sagelib` was tried first and found insufficient: it does not bundle Maxima, which some Sage operations delegate to internally, e.g. certain polynomial factorization code paths — confirmed by a real CI run failing with `RuntimeError: ECL says: ... REQUIRE MAXIMA` when only `sagelib` was installed). See `.github/workflows/ci.yml`.

**Future direction, decided but not started (2026-11-12)**: a separate repository implementing a pure Rust/C/C++ engine to replace SageMath's role in this project's core math is a decided future direction — full-replacement scope (not just the numeric hot path), with a single FFI boundary to [FLINT](https://flintlib.org/) specifically for polynomial factorization (no real pure-Rust/pure-C alternative exists for that one capability, and SageMath itself delegates to FLINT/PARI/NTL for it too — this isn't a compromise unique to this project). Not yet decided: Rust vs. C/C++, the new repo's name, implementation timeline, and whether `lfsr-seq` keeps SageMath as a correctness cross-check engine after the new one exists (there's a precedent for this pattern already in this repo's own `pylfsr`/`lfsr-tools` cross-check extra for GF(2)). See `README.md`'s "Future Direction" section for the user-facing version of this; this entry exists so a future session picking up this file doesn't need to rediscover the decision.

## Architecture

The package is installed as `lfsr-seq` (entry point `lfsr-seq = "lfsr.cli:cli_main"`), version derived from git tags via `setuptools-scm` (see `pyproject.toml`'s `[tool.setuptools_scm]`, `root = ".."` since the package root is one level below the actual git root). The main CLI orchestration lives in `src/lfsr/cli.py`; it delegates to sub-CLIs for advanced features:

| Sub-CLI file | Domain |
|---|---|
| `cli.py` | Core LFSR analysis (input CSV → matrix → periods → polynomials) |
| `cli_advanced.py` | Non-linear, filtered, clock-controlled, multi-output LFSRs |
| `cli_algebraic.py` | Berlekamp-Massey, linear complexity |
| `cli_correlation.py` | Correlation attack framework |
| `cli_nist.py` | NIST SP 800-22 statistical tests |
| `cli_tmto.py` | Time-memory trade-off attacks |
| `cli_ciphers.py` | Cipher implementations (A5/1, A5/2, E0, Grain, LILI-128, Trivium) |

### Core data flow

1. `lfsr/io.py` — reads and validates CSV coefficient vectors
2. `lfsr/field.py` — validates GF order (prime / prime power)
3. `lfsr/core.py` — builds companion matrix `C` over GF(q); computes matrix order
4. `lfsr/analysis.py` — enumerates all states, maps cycles, computes periods; supports parallel enumeration via `multiprocessing` (fork, persistent pool)
5. `lfsr/polynomial.py` — computes characteristic polynomial and its order/factorization
6. `lfsr/synthesis.py` — Berlekamp-Massey algorithm; linear complexity
7. `lfsr/formatter.py` / `lfsr/export.py` / `lfsr/export_latex.py` — output formatting (text, JSON, CSV, XML, LaTeX)

(All paths above are relative to `src/lfsr/`.)

### Subpackages

- `lfsr/advanced/` — `FilteredLFSR`, `NonlinearLFSR`, `ClockControlledLFSR`, `IrregularClocking`, `MultiOutputLFSR` (all inherit from `advanced/base.py`)
- `lfsr/ciphers/` — concrete stream cipher implementations inheriting from `ciphers/base.py`; `comparison.py` benchmarks them side-by-side
- `lfsr/visualization/` — matplotlib-based: state diagrams, period graphs, 3D state space, statistical plots, attack visualization
- `lfsr/ml/` — ML integration: feature extraction (`base.py`), period prediction, pattern detection, anomaly detection, training utilities. Fully wired into the CLI (`--predict-period`, `--detect-patterns`, `--detect-anomalies`, `--train-model`, `--ml-model-type`, `--evaluate-model`).
- `lfsr/examples/` — runnable usage-example scripts, one per major feature area; ships inside the built wheel (declared via `package-data` in `pyproject.toml`) and is runnable post-install as `python3 -m lfsr.examples.<name>`.

### Parallel state enumeration

`lfsr/analysis.py` maintains a **module-level persistent worker pool** (guarded by `threading.Lock`). Pool lifecycle is managed by `shutdown_worker_pool()` registered via `atexit`. Static threading mode assigns fixed state ranges per worker; dynamic mode uses a work queue. Parallel mode is only beneficial for larger register sizes (≥12 bits); the overhead dominates for smaller inputs.

### Sage-dependent lazy loading

`lfsr/__init__.py` exposes all public names but defers sage-dependent imports via `__getattr__` so that `--help` and non-sage code paths work without SageMath being importable.

## Test Structure

Tests live in `tests/` (i.e. `app/tests/`) with a `conftest.py` and shared fixtures in `tests/fixtures/`. Coverage must stay ≥ 90% (enforced by pytest `--cov-fail-under=90` baked into `pyproject.toml`'s `addopts`, applying to *every* pytest invocation including plain `make test`, not just `make test-cov`). **As of 2026-08-14, the gate passes: total coverage is 90.05% (1213 tests passing, 1 skipped, 0 failures).** This was reached across several coverage-closing sessions starting 2026-08-07; see "Known-fixed bug classes" below for the pattern this revealed — untested code in this repo has, without a single exception across every module closed so far, turned out to contain real, sometimes severe correctness bugs. Mark slow tests with `@pytest.mark.slow` and integration tests with `@pytest.mark.integration`.

## Implementation Status

All cryptanalysis and analysis functionality is implemented, CLI-integrated, and now has real test coverage (the last previously-deferred modules — `paper_generator.py`, `benchmarking.py`, and `examples/*` — were closed 2026-08-14). **"Tested" does not retroactively mean "was always correct"** — every module closed across these sessions turned up at least one genuine, previously-undetected bug that had shipped with 0% coverage (see "Known-fixed bug classes" below). A module having tests today is not a guarantee against latent bugs in code paths the tests don't exercise; treat test coverage as a floor, not a ceiling.

### Complete and verified (has real test coverage)
Everything: core LFSR math, all cycle-detection algorithms and parallel enumeration (`analysis.py`), correlation attack framework (`attacks.py`), TMTO attacks (`tmto.py`), NIST SP 800-22 suite (`nist.py`), Grain-128 and other stream ciphers, ML framework (`ml/*`), multi-format export (`export*.py`), advanced LFSR structures (`advanced/`), visualization (`visualization/`), all `cli.py`/`cli_*.py` sub-CLIs, `polynomial.py`, `statistics.py`, theoretical analysis / LaTeX export / paper generator (`paper_generator.py`) / known-results DB, the benchmarking framework (`benchmarking.py`), `optimization.py`, `reproducibility.py`, and the runnable demo scripts (`examples/*`, smoke-tested). A handful of modules sit in the 80-95% range on defensive/rarely-hit branches rather than fully untested — check a module's own `test_*.py` file before assuming a specific code path is exercised.

### Pending
- **Research collaboration tooling** — versioning and annotation features were designed in `dev-docs/plans/` but only the foundational pieces (`reproducibility.py`) are in place.
- **Interactive web dashboard** and **distributed/remote computation** — not started; optional stretch goals.

### Known-fixed bug classes (don't reintroduce; see project memory for the fuller pattern)
- **Wrong/incomplete probability tables copy-pasted or invented instead of taken from the real NIST SP 800-22 spec**: `longest_run_of_ones_test` (invented a 5th category with ~0 expected probability), `random_excursions_test` (reused the *variant* test's constants as a different formula's parameter), `linear_complexity_test` (categorized via exact float equality instead of NIST's real half-integer-boundary ranges, plus a missing "+2/9" term in the deviation formula). All three made every genuinely random test sequence fail with a near-zero p-value — i.e. the NIST randomness test suite was itself failing randomness tests. Fixed 2026-08-07, each independently verified against a published reference implementation (not from memory).
- **Mismatched default arguments**: `non_overlapping_template_matching_test`'s default `block_size=8` couldn't fit its own default 9-bit template (`M-m+1=0`), crashing on the function's own docstring example. Fixed by bumping the default block_size.
- **Unbound polynomial ring generator**: `lfsr.synthesis.berlekamp_massey` referenced a bare `x` that was never bound to the ring's generator (`R.gen()`), crashing on any non-trivial input. This blocked `linear_complexity_test` too, since it depends on this function.
- **String/bytes API misuse**: `RainbowTable`'s reduction-function closure called `bytes(some_str)` without an encoding argument (unconditional `TypeError` in Python 3), making the entire class non-functional. Contrast with the correct sibling pattern in `HellmanTable`.
- **Off-by-one in chain reconstruction loops**: both `HellmanTable.lookup()` and `RainbowTable.lookup()` only checked `chain_length` positions during reconstruction, never the state reached after the final update — so a chain whose distinguished point was reached only at the last step was never found, even though `generate()` legitimately produces such chains.
- **Characteristic polynomial reconstruction from a coefficient list**: the correct formula for `build_state_update_matrix`'s companion matrix is `ring([(-c) % field_order for c in coefficients] + [1])` — i.e. `t^d - c_{d-1}*t^{d-1} - ... - c0`. A wrong version (`ring([1] + coefficients[::-1])`, no negation, wrong order) was used in three places (`ml/base.py`, `ml/training.py`, `cli.py`) and silently produced the wrong polynomial for every input except palindromic GF(2) coefficient vectors (where the bug is invisible), and recurred a fourth/fifth time in `polynomial.py`'s `compute_period_via_factorization`/`detect_mathematical_shortcuts` (reversed coefficient-to-exponent mapping) — verify against `C.characteristic_polynomial()` directly for at least one non-GF(2) case before trusting any future reconstruction.
- **Unbounded retry loops over a finite random search space**: `lfsr/ml/training.py`'s `generate_training_data` had a `while True: draw random coefficients until unseen` loop with no attempt cap. Same bug class recurred in `lfsr.attacks.fast_correlation_attack()`'s candidate-generation loop (`while len(candidates) < max_candidates: draw random state; append if unseen`) — for any LFSR where `max_candidates` exceeds the field's total state space, it hangs forever once every state is already a candidate; reachable via the function's own default `max_candidates=1000` for essentially any small-to-medium demo-scale LFSR. Both fixed with a capped retry count (`max(field_order**d, 100)` attempts) plus a graceful fallback/early-stop rather than an infinite loop.
- **All-zero-coefficient LFSR hang**: `analysis.py`'s `_find_sequence_cycle_enumeration` used to loop until `next_state == start_state`, which never happens for a degenerate (non-bijective) companion matrix's "rho-shaped" trajectories. Fixed to terminate on re-entering *any* visited state.
- **Silent partition data loss in parallel enumeration**: `analysis.py`'s `_partition_state_space` used `chunk_size = max(1, total_states // num_chunks)` with a fixed-size loop, silently dropping trailing states whenever `total_states` wasn't evenly divisible by `num_chunks` — undercounting real results with no error. Fixed by distributing the remainder across chunks explicitly.
- **Wrong Sage API usage crashing every parallel full-sequence-mode call**: `analysis.py`'s `_merge_parallel_results` called `vector(V, ...)` with a `VectorSpace` instance as the first argument; Sage's `vector()` requires a base ring (e.g. `GF(2)`) or no ring at all, never a `VectorSpace`, raising `TypeError` unconditionally in that mode.
- **Producer/consumer queue mismatch causing an infinite loop**: `analysis.py`'s `_process_task_batch_dynamic` read from a shared `task_queue` in work-stealing/hybrid mode even though the producer thread feeds `worker_queues[i]` round-robin per-worker with one sentinel each — workers polling the wrong queue never see their sentinel and spin forever. The highest-impact single parallel-processing fix found.
- **Broken/impossible CLI dispatch paths never caught because the flags were never exercised**: `cli.py` had a raw (non-`int()`-converted) `args.gf_order` string passed as `field_order` to `--tmto-attack`/`--advanced-structure`, a missing `LFSRConfig` import on the `--advanced-structure` path, and — the single most impactful CLI bug found — a stale 7→9-value tuple-unpacking mismatch (`analyze_lfsr` returns a 7-tuple of `(seq_dict, period_dict, max_period, periods_sum, C, CS, d)`, not a characteristic polynomial directly) that broke `--export-latex`, `--generate-paper`, `--compare-known`, `--benchmark`, and `--reproducibility-report` simultaneously. `cli_correlation.py` separately had a parameter (`distinguishing_attack: bool`) shadowing an imported function of the same name, silently breaking `--distinguishing-attack`; never name a bool parameter after a callable you invoke in the same function body. `cli_ciphers.py`'s `load_bits_from_file` used `try: binary_read() except Exception: text_fallback()` to detect text-vs-binary content, which is not a valid detection strategy (a real file's binary read essentially never raises) — the text-file code path was dead. All fixed; see individual commit messages for the exact diffs.
- **A completely broken, always-crashing CLI feature hiding behind an indirection**: `benchmarking.py`'s `benchmark_period_computation` imported `lfsr.core.compute_period_enumeration` for its default `method="enumeration"` — a function that has **never existed anywhere in this codebase**. Since `compare_methods()` calls this unconditionally (outside the try/except that only guards the factorization branch), the CLI's `--benchmark` flag crashed with `ImportError` on every single invocation since it was introduced — 100% failure rate on real, wired, user-facing functionality that nothing had ever exercised. Fixed by wiring the enumeration branch to the real engine, `lfsr.analysis.lfsr_sequence_mapper`.
- **Division by zero and unescaped LaTeX in `paper_generator.py`**: `generate_discussion_section` divided by `theoretical_max_period` with no guard against it being 0 (reachable via an empty-coefficients input, or trivially via any empty/partial `analysis_results` dict); fixed with a guard. Separately, user-supplied `title`/`author`/`research_focus`/observation strings (reachable via `--generate-paper` CLI args) were f-string'd into LaTeX with no escaping of reserved characters (`\ { } % $ # _ & ^ ~`) — `%` silently truncated lines as a comment, `_`/`&` broke compilation, a literal `}` unbalanced braces; fixed with a new `escape_latex()` helper (implemented as a single regex substitution pass, since sequential `.replace()` calls re-escape the literal braces inside their own replacement text, e.g. `\textbackslash{}`).
- **Dangling calls to never-defined functions**: `examples/correlation_attack_example.py`'s `main()` called `example_fast_correlation_attack()`/`example_distinguishing_attack()`, neither of which was ever implemented — crashed with `NameError`→`SystemExit(1)` on every run, after the earlier examples had already printed. Fixed by implementing both functions.
- **Parallel-enumeration speedup figures were fabricated/unverifiable.** All specific multipliers were stripped from docs; do not re-add one without a real, checked-in, multi-run benchmark.

### Known limitations
- **Update (2026-11-11): parallel enumeration's net speedup is restored, independently measured at ~1.65x for 16-bit LFSRs at 2 workers on a quiet host (serial 6.63s vs. parallel 4.02s, `periods_sum` exactly matching serial).** This followed a multi-round investigation (2026-10-21 through 2026-11-11): round 7 found the previously-documented "~1.21x at 2 workers" claim no longer held (parallel was instead >20x slower / hung indefinitely); round 8 fixed two real bugs — a `multiprocessing.Manager()`-based IPC layer that added per-state overhead for no correctness benefit (`_merge_parallel_results` already deduplicates correctly by min_state after all workers finish, so in-run cross-worker synchronization wasn't needed) and a sentinel-delivery race that could drop a worker's stop signal and hang it forever — which fixed correctness/termination but did NOT restore net speedup (still 0.81x at 2 workers, worse at more). Round 9 found the real remaining cause: each worker was making **3 separate full O(period) passes with real Sage matrix multiplies per cycle** (find period, find min_state for dedup, mark states visited) where serial does 1; cross-worker cycle-claim collisions, the originally-suspected cause, were independently measured and confirmed to essentially never happen in practice (`states_skipped_claimed=0` across real runs). Fixed by fusing all 3 passes into 1 in both parallel paths (static-partition and dynamic/work-stealing). A first, single-shot microbenchmark of this fix misleadingly showed it as *slower* — caught as a measurement-ordering/warm-up artifact before being trusted, by rerunning alternated and repeated across 8 trials; don't repeat that mistake when re-measuring this area. Do not re-add a specific speedup multiplier beyond what's stated here without a fresh, checked-in, multi-run benchmark, per the rule two lines above — the ~1.65x figure above is itself exactly that kind of benchmark, done 2026-11-11, and should itself be re-verified (not assumed) if this area is touched again later and enough time has passed that host/dependency conditions may have drifted.
- Worker redundancy when cycles span partition boundaries is no longer believed to be the dominant cost as of 2026-11-11 (see the update above) — it is a real, still-present, minor inefficiency (same accepted trade-off as before), but the per-cycle 3-pass redundancy fixed in round 9 was the actual major contributor to parallel's prior underperformance, not this.
- SageMath's PyPI incompatibility means `pip install lfsr-seq` can never be a fully self-contained install; this is a standing constraint, documented prominently in `README.md`/`app/docs/installation.rst`, not something further packaging work can resolve.
- `HellmanTable.lookup()`/`RainbowTable.lookup()` cannot disambiguate which of several chains sharing the same `end_state` a target belongs to (returns whichever it finds first) — a fundamental limitation of passing only the target state with no chain-identifying information, not something the 2026-08-07 fixes addressed.
- `overlapping_template_matching_test` uses a naive Poisson approximation (acknowledged in its own code comment) rather than NIST's more accurate recursive formula for overlapping-match probabilities; empirically over-predicts matches and under-predicts zero-match blocks, causing most genuinely random sequences to fail. Not yet fixed.
- **`analysis.py`'s `lfsr_sequence_mapper_parallel_dynamic` has 2 intentionally-undocumented-as-tested, genuinely reachable code paths left uncovered as of 2026-11-25: a 30s producer-thread watchdog timeout, and a cleanup-of-cleanup `except Exception: pass` inside the outer emergency-fallback handler.** Both are real defense-in-depth for genuine failure modes (a hung producer thread; an unexpected exception during parallel processing falling back to serial), not dead code — closing them would require forcing an artificial hang or a cleanup-time-failure-during-an-outer-failure scenario, judged not worth the brittleness. A third, previously-flagged "gap" (`get_or_create_pool`'s `use_persistent_pool=False` path) turned out to be genuinely unreachable dead code with no real driving use case — removed outright rather than retrofitting a public parameter just to make it testable (deleting dead code beats manufacturing reachability to hit a coverage number). **Update (2026-11-25):** a separate, later investigation found and closed a 3rd previously-uncovered gap in the same function — `producer_thread`'s own `except Exception as e: producer_error[0] = e` (and the orchestrator's `if producer_error[0]: raise RuntimeError(...)` check that consumes it) had never been exercised; fixed with a test that forces a real `Manager().Queue()` proxy's `put()` to raise quickly (not via the 30s watchdog, which remains intentionally untested per above). The same investigation also deleted real dead code in this function: an `else:`/`elif use_work_stealing:` "original shared queue" fallback and a redundant always-true `if not cycle_claimed: continue` check, both confirmed unreachable because `use_work_stealing` is hardcoded `True` with nothing in the codebase able to set it `False`. `analysis.py` coverage: 96.95% as of this fix (1213 statements, down from 1259 after the dead-code removal; 37 missed).
