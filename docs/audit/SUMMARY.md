# Audit summary: what was actually built, what is proven, what is missing

Date: 2026-12-02. Evidence-based audit, no feature implementation in this pass.
Full evidence: `website-features.md`, `feature-matrix.md`, `keyassort-ui-map.md`,
`compatibility.md`, `stack-fit.md`, `approach.md`, `sources/`.

> Implementation after the audit is tracked in
> [`WAVE1-STATUS.md`](WAVE1-STATUS.md): 252 tests pass, the clustering writer
> was opened by KeyAssort 3.2.5, and the remaining gaps are listed there.

## 1. Did we extract and implement the whole program?

No. The current keyassort-oss is a **format-compatible toolkit**, not a full
KeyAssort clone.

- Website feature catalog: **174** features (83 core, 63 nice, 28 out-of-scope).
- Our coverage: **16 implemented, 43 partial, 67 missing, 48 not-applicable**.
- Core features: **12 implemented, 26 partial, 35 missing, 10 not-applicable**.
- Weighted core coverage: **34.2%** (partial counts half; network/Windows-only
  rows are removed from the denominator, not counted as wins).

Strong areas: `.kap` format and crypto (PRJ 61%), tree/group editing (STR 56%),
generic import/export and full category paths. Weak areas: clustering (CLU 8%),
cleaning (CLN 21%), niche leaders (NIC 0%), positions (POS 15%), import/export
matrix (IO 28%).

Top missing features: hard/soft/middle clustering, stop words, implicit
duplicates, multi-step filters, Key Collector 4 import/export, semantic
expansion, three-sheet Excel export.

## 2. How is completeness verified?

We can prove **API-level and format-level coverage**, not 100% behavioural
equivalence.

What is proven:

- The feature list is not from memory: it is extracted from the vendor site
  (174 rows, every row sourced) and the running Windows app (menus, tabs,
  dialogs, 24 screenshots).
- The .NET surface is inventoried: **447 real `KeyAssort*` types** (ILProtector
  thunks removed), mapped to features in `feature-matrix.md`.
- The implemented scope is behaviourally tested: full write cycle, schema
  identity, crypto known-answer, 14,001/14,001 values decrypted by KeyAssort's
  own `Security.Encryptor`, exact round-trip on `(group_path, phrase)`, and
  **KeyAssort 3.2.5 opened a file written by our tool** with the `OSS COMPAT
  TEST` group visible (`screenshots/22-open-test-compat-kap.png`).
- Compatibility confidence: high for the tested scope; medium for 500k-scale
  and legacy/plaintext data.

What is not proven:

- Behavioural equivalence for missing features (they do not exist).
- Clustering parity (no engine yet).
- UI parity (web UI is not the WinForms dual-pane workspace).
- Performance parity at 500k (measured, but fixes not yet applied).

## 3. Is the stack suitable for big data?

Measured on this machine (Zen2 6C/12T, 16 GB, Python 3.14, SQLite 3.50):

| Dataset | info | search | export CSV | import |
| --- | ---: | ---: | ---: | ---: |
| real 12,246 | 0.17 s | 0.55 s | 0.73 s | 332 rows/s |
| 100k | 2.09 s | 5.98 s | 9.55 s / 315 MB | 21.9 rows/s |
| 500k | 16.27 s | 37.0 s | 57.9 s / 1.40 GB | 4.4 rows/s |
| 1M | 37.1 s | 93.7 s | 120.2 s / 2.76 GB | 2.2 rows/s |

Verdict: **as written today, adequate for ~100k result phrases, not 500k.**
The stack is not the limit; four implementation problems are:

1. O(n²) import: no index on `Phrases(Phrase)`, per-row `MAX(SortOrder)` scans.
2. `_group_language_counts()` joins every phrase on every info/tree request.
3. CSV/XLSX export materialises every row as a `Phrase` object.
4. Search decrypts every row on every query.

Measured fixes: three indexes make import 13-15k rows/s (~40 s for 500k);
lazy language counts 0.69-2.31 s; FTS5 sidecar answers in <10 ms; streaming CSV
does 550k rows in 10.1 s / 83 MB. With these P0 fixes, 500k is comfortable for
this tool's scope. Clustering tokenisation/candidate generation is cheap
(2.6-7.7 s estimated for 100k); scoring and graph clustering are the unknown.

## 4. Copy/reverse vs recreate from scratch?

The right layer is the **file format**, not the protected binary. Evidence:

- KeyAssort.exe is ILProtector-packed: **5,113 method bodies are stubs (~96%)**,
  strings are stubs, and the live process has **no second decrypted module**.
  ILSpy sees the shape, not the arithmetic.
- de4dot detects ILProtector but fails because its `Protect.dll` is native-only
  in this build.
- There is no CLI and no COM; UI automation is the only external driver.
- The `.kap` format is SQLite + AES and is fully reproducible.
- The original app can be used as a **golden-output oracle** for tests, never as
  a runtime dependency.

Recommendation: keep the format-compatible reimplementation, use the original
as an oracle, and do not attempt a full IL port now.

## 5. Decision needed

The audit leaves one scope decision, not a technical one:

- **A. Core parity (recommended):** SERP data in/out, cleaning (stop words,
  duplicates, filters), clustering v1 (soft/middle/hard as threshold presets,
  calibrated on a golden corpus), three-sheet export, KC4 import/export.
  Defer live collection and positions (import their data instead).
- **B. Full parity:** all 174 features, including XMLRiver collection,
  positions, scheduled checks and the dual-pane WinForms-like workflow.
- **C. Hybrid:** our format/editor + the original app for clustering/collection
  via UI automation. Fragile, Windows-only.
- **D. Full IL port:** JIT-capture the protected bodies and port the C# logic.
  Highest effort, uncertain payoff.

Recommended sequence for A: (1) golden-corpus harness, (2) SERP data in/out,
(3) cleaning tools, (4) clustering v1 with an explicit divergence policy,
(5) three-sheet export and KC4 import/export.
