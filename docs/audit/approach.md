# Approach: format-compatible reimplementation vs IL port vs hybrid

Status: audit decision document. No source changes.
Date: 2026-12-02.
Scope: choose the engineering strategy for keyassort-oss. Evidence below was
produced on this machine against the installed KeyAssort 3.2.5 and the live
process, not taken from documentation.

---

## 0. Answer first

**Recommendation: stay on option A (format-compatible reimplementation) and add
option C in its *oracle* form only — the original application as a conformance
test generator, never as a runtime dependency.**

Concretely:

- keep the whole current code base (format, crypto, editing, import/export,
  language tools, CLI, web UI, 133 tests);
- next milestone is **SERP data in/out** (`SprUrls`, `UrlsAll`, `ListUrls`),
  because clustering cannot be built or tested without it and it is pure format
  work;
- then **clustering v1** (URL-overlap, soft/middle/hard as threshold presets),
  calibrated against golden fixtures produced by the original app;
- **do not** attempt a full IL port now: it is blocked by ILProtector in a way
  that is measured and reproducible (§3), and the metadata that *is* available
  is enough to fix the shape of every feature but not its arithmetic;
- **do not** rebuild SERP collection, Wordstat collection, proxies/captcha, the
  WinForms UI, undo/redo, SQL-CE legacy support, or the ClickOnce updater.

Biggest risk: the clustering result will not match the original closely enough
to be trusted by users who switch between the two tools. Mitigation is a golden
corpus and an explicit, published divergence policy — not more reverse
engineering (§4.5).

First three concrete steps are in §4.2.

---

## 1. Verified state of the evidence

Everything in this section was executed today; commands are in the appendix so
the numbers can be reproduced.

### 1.1 Toolchain — the brief's premise is wrong in one important place

| Claim in the brief | Actual state on this machine |
| --- | --- |
| "dotnet SDK is NOT installed" | **False.** .NET SDK 8.0.416 is installed at `C:\Program Files\dotnet`; it is simply not on `PATH`. `dotnet --list-runtimes` shows `Microsoft.NETCore.App 8.0.22`. |
| ".NET Framework is installed" | True. `C:\Windows\Microsoft.NET\Framework64\v4.0.30319`; the live process reports CLR `4.8.10009.0`. |
| de4dot / dnSpy / ILSpy available | **None preinstalled.** No mono, no `ildasm`, no `dnSpy`, no `ilspycmd`, no NuGet cache. All had to be fetched. |
| ILProtector protects the app | Confirmed, and the mechanism is now pinned down (§1.3). |

Because the SDK exists, `ilspycmd` installs in one command and a full C#
decompile of the 10.7 MB assembly takes 12.6 s. Tooling cost for "read the
metadata" is therefore near zero; tooling cost for "read the bodies" is not
(§3).

### 1.2 What ILSpy produces

`ilspycmd 8.2.0.7535` on `KeyAssort.exe` (needs
`DOTNET_ROLL_FORWARD=LatestMajor`, the tool targets net6.0):

- 92,250 lines / 1.76 MB of C# in 12.6 s;
- **5,113 method bodies are of the form**
  `((a)global::<Module>.Invoke(6739))(this, clusterID)` — a delegate field, a
  method id, a call;
- **385 string literals are `global::<Module>.String(2839)`** — literals are
  encrypted too, so even `static readonly` strings are invisible;
- the highest method id seen is 6,868;
- a brace-window heuristic counts 4,188 stub bodies against 82 real bodies in
  the same file, i.e. **≈96 % of method bodies carry no logic**.

Not everything is protected: `KeyAssort.Security.Encryptor..cctor` decompiles
to a real 125-byte body (that is where the AES key/IV come from), and
auto-property getters/setters are always real (36–40 bytes). ILProtector
protects selectively; the selection is not visible from metadata.

`<Module>` itself is small and fully readable: two static delegate fields
(`Invoke`, `String`) and two `DllImport("KeyAssort32.dll"/"KeyAssort64.dll",
EntryPoint="P0")` declarations, invoked from `<Module>..cctor` with
`Marshal.GetIUnknownForObject(typeof(<Module>))`. That is the complete public
surface of the protector.

### 1.3 What the live process shows

`Microsoft.Diagnostics.Runtime` 3.1.512801 attached to the running
`KeyAssort.exe` (PID 26812, 250 MB working set):

```
CLR: 4.8.10009.0
MOD 19819690000 size=10706944 name=...\KeyAssort.exe dyn=False pe=True
total modules: 31
```

- exactly **one** KeyAssort module, backed by the file on disk, **not dynamic**;
- **no second, decrypted copy of the assembly** in the process, and no
  `Reflection.Emit` modules;
- `KeyAssort.Clustering.ClusteringHard.Clusterization` reports `il=44` and the
  bytes `7E-01-00-00-04 20-53-1A-00-00 6F-...` = `ldsfld <Module>::Invoke`,
  `ldc.i4 6739`, `callvirt Invoke`. The stub is what is loaded, in memory, at
  runtime.

**Consequence:** the original bodies are not resident in any managed module.
ILProtector decrypts them per method inside its native runtime and either JITs
or interprets them from a private buffer. No amount of `dotnet-dump`,
`dnSpy attach` or ClrMD will show them; they are not in the module image.

### 1.4 What de4dot does

de4dot 3.1.41592.3405 (built from source, `netcoreapp3.1`, because the GitHub
release page is empty and the AppVeyor artifact in the Chocolatey package is
dead):

```
Detected ILProtector (D:\Temp\kaapp\KeyAssort.exe)
Cleaning D:\Temp\kaapp\KeyAssort.exe
Runtime file versions:
  Version: UNKNOWN (D:\Temp\kaapp\KeyAssort32.dll)
  Version: UNKNOWN (D:\Temp\kaapp\KeyAssort64.dll)
ERROR: Could not find 'Protect' assembly
   at de4dot.code.deobfuscators.ILProtector.DynamicMethodsDecrypter.Initialize()
```

de4dot *recognises* the protector but cannot decrypt: its ILProtector module
expects a **managed** `Protect.dll` runtime that it can load and call. This
build ships a **native-only** runtime renamed to `KeyAssort64.dll` with a single
export `P0`, so there is nothing for de4dot to call. This is a hard stop, not a
configuration problem.

### 1.5 What is recoverable without any IL

| Artefact | State | Source |
| --- | --- | --- |
| Type names, namespaces, nesting | complete | `docs/dotnet-types.json` (8,199 types, 0 load errors) |
| Method signatures incl. parameter names and generic args | complete | same |
| Fields, properties, events, attributes | complete | same |
| `const` values (enums, 51 string literals) | complete | same |
| `static readonly` values and all other strings | **lost** (cctor bodies) | — |
| Method bodies / control flow / numeric thresholds / inline SQL | **lost** (≈96 %) | — |
| The project schema | complete and authoritative | `UpdateDBv3.db` → `ScriptsCreateDB`, mirrored in `docs/schema.sql` |
| Runtime behaviour | fully observable | run the app, diff `.kap` files |

The `dotnet-api.md` dump is therefore a **specification of the API surface**, not
a source of algorithms. It is enough to know that
`Clustering.Clusterization(int clusterID)` exists and takes a cluster id; it is
not enough to know what it computes.

### 1.6 Baseline of the current project

- `src/` 4,896 LOC across 12 modules; `tests/` 133 tests, 132 pass / 1 skip
  (verified today).
- Feature coverage: open/read/write `.kap`, tree and phrase CRUD, CSV/XLSX
  import/export, language split/organise, validate, vacuum, CLI, web UI.
- Measured on the real 51.3 MB project (`bozzone.kap`: 14,389 `Phrases`,
  13,209 `ResTable` rows, 565 `Clusters`, 278,000 `SprUrls`, 132,301 `UrlsAll`,
  21 tables):

| Operation | Wall time |
| --- | ---: |
| `info` / `stats` / `tree` / `groups` | 0.43–0.48 s |
| `search` (3,436 hits) | 0.88 s |
| `validate` (incl. `integrity_check`) | 1.43 s |
| `export_csv` (12,246 rows) | 1.05 s |
| `export_xlsx` (12,246 rows) | 3.09 s |
| `import_csv` (500 rows) | 1.86 s |
| `vacuum` | 0.94 s |

These are format and editing numbers. **No clustering benchmark exists yet**,
and the 500k-phrase case has not been measured (only 10k synthetic). Any claim
about "Python is fast enough for 500k" is currently an extrapolation, and this
document treats it as such.

### 1.7 The original has no programmatic interface

`KeyAssort.Program::Main` is `[STAThread] private static void Main()` — **no
arguments, no CLI, no exit codes, no COM server**. Every entry point is a
WinForms event handler. This single fact decides most of option C (§2.3): the
only way to drive the original from outside is UI automation, which the
compatibility agent in this audit is already doing with `SendKeys`, window
rectangles and screenshot OCR-style checks (`.compat-tmp/click*.ps1`).

---

## 2. The options

### 2.1 Option A — format-compatible reimplementation (current path)

**Reusable:** 100 % of the current code; the `.kap` schema and crypto (already
verified byte-for-byte); every DAL semantic that is visible in method
signatures (`AddListCluster`, `UpdateSortOrder`, `GetNextID`, `EnsureBasket`,
`ResetСlusteringOfTab`, …); the whole test suite.

**Not reusable:** the original UI, and any algorithm whose details live in a
protected body.

**Effort to parity (one experienced dev, estimates):**

| Feature | Days | Confidence |
| --- | ---: | --- |
| SERP in/out (`SprUrls`, `UrlsAll`, `ListUrls`) | 2–3 | high — pure format work |
| Clustering v1 (URL overlap, 3 modes, presets) | 8–12 | medium — thresholds unknown |
| Calibration against the original | 3–5 | medium |
| Positions import/export + statistics | 3–5 | high — schema documented |
| Structure / niche leaders (aggregates over existing tables) | 3–5 | high |
| SERP collection (Yandex XML/XMLRiver, Google, proxies, captcha) | 10–20 | low — network long tail |

**Risk:** algorithm mismatch is the real one, not engineering. The vendor
claims clustering "takes synonyms, transliteration and other close spellings
into account" — if true, the engine is not plain URL-overlap and the soft mode
in particular may do text-level merging that we cannot see. Everything else
(positions, structure, export) is deterministic SQL over a documented schema.

**Legal:** clean. A data format is not copyrightable; behaviour reimplemented
from observation is ours; the MIT licence stays honest. No original code is
copied.

**Maintainability/testability:** best of all options. Pure Python, deterministic
outputs, pytest, golden `.kap` fixtures, no Windows dependency for the core.

**Parity ceiling:** ~90 % of offline functionality; the remaining 10 % is SERP
collection quality and exact clustering thresholds.

**Big data:** SQLite is not the bottleneck at 500k rows. The two real costs are
(a) per-phrase AES decryption in Python (~30–60 µs each → ~20 s for a 500k full
pass, solvable with a cache or a batch decrypt) and (b) clustering pair
generation, which needs an inverted index and `scipy.sparse`, not a Python
double loop.

### 2.2 Option B — full IL port

**Reusable:** in principle everything. In practice, and today: the metadata
skeleton (names, signatures, fields) plus whatever the 2 % of readable bodies
contain. The `Clustering*`, `*DAL`, `Import*`, `Export*` classes are 100 %
stubs, so the algorithms must come from somewhere else.

**Blocked by ILProtector in a measured way** (§1.3, §1.4): the bodies are not in
the module, de4dot cannot call the native runtime, and there is no managed
`Protect.dll`. To get the bodies one of these must be built:

1. **JIT-capture** — hook `ICorJitCompiler::compileMethod` (or run a CLR
   profiler and use `ICorProfilerInfo::GetILFunctionBody` in
   `JITCompilationStarted`). Works only if the protector JITs decrypted IL
   rather than interpreting it. 2–5 days, uncertain until tried.
2. **Trace the native interpreter** — the 254 handlers at
   `0x180006950`–`0x1800108d0` decode and execute the protected bodies; logging
   executed opcodes would give semantics but not readable code. 3–7 days,
   high effort per method.
3. **Behavioural fitting** — not really IL recovery, but it produces the same
   result for a fraction of the cost (this is option A's calibration step).

**Effort:** 2–5 days of tooling before the first line is ported, then 15–25 days
to port the ~40–60 methods that matter, plus the DAL glue they depend on.

**Risk:** high and front-loaded. If the JIT-capture spike fails, the whole
option collapses back to A with the tooling cost already spent.

**Legal:** the decompiled C# is a derivative work of a freeware-but-not-open
binary. Reading it to learn the algorithm is permitted for interoperability in
the EU (Directive 2009/24/EC art. 6) and in the RF (ГК РФ ст. 1280). Copying it
verbatim into an MIT project is defensible but arguable. The safe pattern is:
decompiled code is a **specification**, our code is written from it.

**Maintainability:** medium. Ported code is testable, but its source of truth is
a decompiler output that changes with every KeyAssort release.

**Parity ceiling:** highest — 100 % by construction, including the thresholds
and the odd edge cases.

**Big data:** depends on the target language; a C# port would match the original
by definition.

### 2.3 Option C — hybrid / wrapper

Two different things hide under this label and they must be scored separately.

**C1 — runtime wrapper.** Our format layer plus the original engine, driven
somehow.

The "somehow" is the problem: `Main()` takes no arguments (§1.7), there is no
CLI, no COM registration, no exit codes. The realistic mechanisms are:

| Mechanism | Verdict |
| --- | --- |
| Command line | does not exist |
| COM / IDispatch | not registered; the IDispatch marshalling in `KeyAssort64.dll` is the protector's plumbing, not an app API |
| UI automation (SendKeys, UIAutomation, window rects) | works, already proven in this audit, but brittle: modal dialogs, DPI, focus, Russian labels, no error channel |
| Reference the assembly as a library | technically possible (`.exe` is a normal assembly, CLR 4.8), but every entry point is a WinForms handler and the DAL is a **static** `SQLiteConnection` with a global writer lock; the clustering API also takes `Action<...> Show_frmNewGroup` and a `ProgressReporter`. You would drag WinForms into a headless tool. |
| Embed the native runtime | pointless: it is the protector, not the engine |

**Effort:** 3–5 days for a UI-automation wrapper that handles one workflow
("open project, run clustering with these settings, save"), 5–10 more days to
make it survive real use. Ongoing cost forever.

**Risk:** high. Any UI change in a KeyAssort update breaks the wrapper; the
wrapper is Windows-only and cannot run in CI without a desktop session.

**Legal:** cleanest of all — we are literally running the original.

**Parity:** 100 % by definition, for the features that have a UI path.

**Maintainability:** worst. No unit tests for the engine, only end-to-end runs.

**Performance:** identical to the original.

**C2 — oracle.** Not a runtime option: use the original app **offline** to
produce golden inputs/outputs, check them into `tests/fixtures`, and treat them
as the conformance target for A. Cost: a few hours per scenario, done once. It
is the single highest-leverage use of the original binary and it does not make
the product depend on it.

### 2.4 Option D — rewrite in C#/Rust/Go with the same format

**Reusable:** the format layer (transliterated), the schema knowledge, the test
corpus. Not the Python code itself.

**Effort:** 30–50 days to reach A's current feature set, plus the clustering work
on top. The rewrite itself is mechanical; the risk is that it happens before the
features exist, so the project delivers nothing new for a month.

**Risk:** medium. No unknown unknowns, just cost.

**Legal:** clean.

**Maintainability:** good, but a second ecosystem (build toolchain, packaging,
CI) for a project whose data volumes are 50 MB files.

**Parity:** same as A — the language does not help with unknown thresholds.

**Performance:** best. This is the only reason to do it.

**Key point:** C# would be the natural target *if* we could read the original
code, because the port would be near-verbatim. We cannot read it (§1.3), so the
"port" is a reimplementation and the language choice is free — which removes
C#'s main advantage. Rust/C# only wins if Python clustering misses the
performance target, and even then the right move is a native extension module
behind A's existing boundary, not a rewrite (§4.6).

---

## 3. IL unpacking: exactly what is and is not blocked

| Question | Answer | Evidence |
| --- | --- | --- |
| Is the metadata intact? | Yes, 100 %. 8,199 types, 27,995 methods, 838 properties, 0 loader errors. | `docs/dotnet-types.json`, `docs/dotnet-api.md` |
| Are method bodies readable on disk? | No. ≈96 % are `ldsfld Invoke; ldc.i4 <id>; callvirt`. | ILSpy output, §1.2 |
| Are they readable in memory at runtime? | No. One module, PE-file backed, no dynamic modules, stub IL confirmed via ClrMD. | §1.3 |
| Does de4dot help? | No. Detects ILProtector, then `Could not find 'Protect' assembly`. | §1.4 |
| Does dnSpy/ILSpy help? | Only for the 2 % of unprotected bodies. Attaching shows the same stubs. | §1.2, §1.3 |
| Is the native DLL the engine? | No. It is ILProtector's runtime (CLR 2.0 host, PE loader, 254 opcode handlers, Crypto++). | `docs/native-core.md` |
| Is the schema blocked? | No. It is data, and `UpdateDBv3.db` contains the authoritative DDL. | `docs/schema.sql` |
| Are strings blocked? | Mostly yes: 385 `<Module>.String(id)` calls; only `const` literals survive. | §1.2 |
| Are constants/thresholds blocked? | Yes, unless they are `const` or in a readable `.cctor`. | §1.2 |

**Three routes to the bodies, in cost order:**

1. **JIT-capture (2–5 days, uncertain).** Hook `compileMethod` or write a CLR
   profiler. If ILProtector JITs decrypted IL, this yields real IL for every
   method that runs, which is exactly the set we care about. If it interprets,
   this yields nothing and the spike is wasted.
2. **Native interpreter trace (3–7 days, certain but coarse).** Instrument the
   dispatch tables, log opcode + operand per method id. Gives semantics, not
   code; good for verifying a hypothesis, bad for porting 50 methods.
3. **Behavioural fitting (0 days of tooling, ongoing).** Run the original on
   crafted inputs, diff the `.kap`. Produces no code but produces the *only*
   thing that ultimately matters: matching output.

**Verdict:** IL unpacking is feasible in principle and *not* worth blocking the
roadmap on. The metadata already answers "what exists"; only "how it computes"
is missing, and that is cheaper to fit than to extract.

---

## 4. Recommendation and sequence

### 4.1 What to keep

Everything in `src/keyassort/`: `crypto.py` (verified parameters), `db.py`,
`kap.py` (the format contract with its invariants), `models.py`,
`importer.py`, `exporter.py`, `languages.py`, `validate.py`, `cli.py`,
`web/`. The test suite stays and grows. The web UI is the differentiator
against the original (headless, scriptable, local-only), so it is not
"replacing the WinForms UI" — it is a second interface to the same files.

### 4.2 Next three concrete steps

1. **Golden corpus harness (2–3 days).** Define 5–8 scenarios (import a fixed
   CSV, cluster with each mode, move phrases, export). Produce the expected
   `.kap` and CSV once by hand in the original app, store them under
   `tests/fixtures/golden/` (small, anonymised). Add a pytest marker
   `@pytest.mark.golden` that compares row sets, not bytes. This converts the
   original from "a program we guess at" into "a specification we test
   against", and it is a prerequisite for every later step.
2. **SERP data in/out (2–3 days).** `SprUrls`, `UrlsAll`, `ListUrls` read/write
   with the same invariants as the DAL (`id_url` allocation, the empty
   placeholder row 18, per-engine `SearchSystem`, the `nps`/`prSpectr`/
   `prNewRes`/`Disabled` flags). CLI: `ka serp import/export/stats`. Exit
   criterion: import 278k rows into a copy of the real project, re-export,
   diff — and the original app opens the file without a migration prompt.
3. **Clustering v1 (8–12 days).** Load `(phrase, url, npp)` from `SprUrls`,
   filter by the four flags, build an inverted index, compute Jaccard/overlap on
   candidate pairs, map soft/middle/hard to threshold presets, write
   `Clusters` + `Phrases.Cluster` with the same `SortOrder`/`Visible`
   conventions the DAL uses. Exit criterion: on the golden corpus, ≥80 % of
   phrase→cluster assignments agree with the original, and the file opens in
   KeyAssort.

### 4.3 What to add after that

4. Positions (`Positions`, `PositionColumnsSettings`, `RelevantURL`) and
   statistics/export — deterministic SQL, low risk.
5. Structure helpers and niche-leader aggregates — also SQL over existing
   tables.
6. SERP collection behind a plugin interface (Yandex XML/XMLRiver, Google),
   with proxies/captcha as an opt-in extra. This is the only network-bound
   part; it must not block the offline core.

### 4.4 What not to rebuild

- the ILProtector runtime or anything in `KeyAssort32/64.dll`;
- the WinForms UI (we have a web UI; a desktop shell is a later option);
- undo/redo (the `Undo` tables exist; add only if users ask);
- SQL Server Compact legacy import (`.sdf`) — one-way converter, low value;
- KeyCollector XML import/export — nice-to-have, not core;
- the ClickOnce updater, licence handling, DPI/font helpers, watchdog;
- Wordstat/SERP parsing internals — replace with our own clients, not a port.

### 4.5 Divergence policy (the honest part)

The clone will not reproduce the original cluster for cluster. Publish that:
document the algorithm we implement, the thresholds we chose, and the measured
agreement on the golden corpus. A tool that says "here is my algorithm and it
agrees with KeyAssort on 84 % of assignments" is more trustworthy than one that
claims exactness and quietly differs. This is also what makes the calibration
step in §4.2(3) a *product* feature rather than a chore.

### 4.6 Performance contingency

If Python clustering misses the vendor's "100k in a couple of minutes" by more
than 2×, do **not** rewrite the project. Extract the pair-scoring kernel into a
Rust extension (PyO3) or a C# assembly behind the existing `KapProject`
boundary. The format layer, CLI, web UI and tests stay. This is option D applied
surgically, and it is only cheap because A keeps the boundary at the format
layer.

---

## 5. Decision matrix

Weights reflect what this project is for: a trustworthy offline toolkit, not a
benchmark entry. Scores 1–5, higher is better. "Cost" is scored as inverse
effort to the next milestone, "risk" as inverse probability of a dead end.

| Criterion | Weight | A (format-compatible) | B (IL port) | C1 (runtime wrapper) | D (rewrite) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Feature-parity ceiling | 0.15 | 3 | 5 | 5 | 3 |
| Cost to next milestone (inverse) | 0.15 | 4 | 2 | 4 | 2 |
| Risk of dead end (inverse) | 0.15 | 4 | 2 | 2 | 3 |
| Legal cleanliness | 0.10 | 5 | 2 | 5 | 5 |
| Maintainability / testability | 0.15 | 5 | 3 | 2 | 4 |
| Portability / deployability | 0.10 | 5 | 3 | 1 | 4 |
| Big-data performance | 0.10 | 2 | 4 | 4 | 5 |
| Reuse of existing work | 0.10 | 5 | 2 | 5 | 3 |
| **Weighted total** | 1.00 | **4.10** | 2.90 | 3.45 | 3.50 |

Reading the matrix:

- **A wins** because it is the only option that converts work already done into
  progress and keeps the failure modes local.
- **D is second** on paper and last in practice: it scores well on everything
  except the one thing that matters now — it does not ship features this month.
  It is a contingency, not a plan (§4.6).
- **C1 is third**: perfect parity, but the product becomes a Windows-only
  puppet of a GUI it does not control. Its score would jump if KeyAssort ever
  ships a CLI or COM API.
- **B is last** despite the highest ceiling, because its cost is front-loaded
  and *unbounded*: nobody can say how long the JIT-capture spike takes until it
  is done.

Sensitivity: if the "cost to next milestone" weight is halved and "parity"
doubled, B rises to ~3.1 and A falls to ~3.9 — A still wins. If the
performance weight is tripled, D overtakes A. That is the honest shape of the
decision: A unless throughput becomes the product.

---

## 6. What would change my mind

Each trigger has a threshold, so this section is actionable rather than
decorative.

1. **A JIT-capture spike succeeds** (≤2 days, ≥90 % of protected bodies yield
   real IL). Then switch to **B-lite**: keep A's product but port the ~40
   algorithm methods verbatim instead of fitting them. Cost drops to ~5 days
   and parity goes to ~99 %. This is the single most valuable experiment left.
2. **Golden-corpus agreement stays below 80 % after calibration**, and the
   mismatch is systematic (not noise). That means clustering is not URL overlap
   and the hidden logic matters. Escalate to B-lite (trigger 1) or accept a
   documented divergence (§4.5).
3. **500k-phrase clustering exceeds ~5 minutes** after optimisation with
   `scipy.sparse` and an inverted index. Then extract the kernel to Rust/C#
   (§4.6). Do not rewrite the format layer.
4. **KeyAssort ships a CLI or a COM/automation API.** C1's main objection
   disappears; a wrapper becomes a legitimate 2-day integration and could even
   be offered as an optional backend.
5. **The `.kap` schema changes** (`Properties.VersionProjectDB` 17+) and our
   writer can no longer produce files the app accepts. That is a format-layer
   emergency, not an architecture change: fix `kap.py`, and use the original as
   the migration oracle.
6. **The licence changes** from freeware to paid/commercial. A stays clean
   (we only read files); C1 acquires a licensing dependency; this is another
   reason not to build the product on top of the original binary.

---

## 7. Open questions this document does not settle

- Exact similarity metric and per-mode thresholds (soft/middle/hard) — must be
  fitted, not read.
- Whether "synonyms and transliteration" is a real text-normalisation stage in
  the engine or marketing copy about SERP overlap.
- What `StrongClustering` 1..3 and `Migration` change numerically.
- Whether the 7-level bucket ladder in the native DLL
  (`18/25/71/198/540/1434`, `docs/native-core.md` §5.3) is used by the managed
  clustering code — cheap to test against real projects once clustering exists.
- Whether `ExtendSemantic` and site clustering are separate algorithms or
  parameterisations of the same one.

None of these block the sequence in §4.2; all of them are answered faster by a
golden corpus than by an IL port.

---

## Appendix: reproduction

```bash
# 1. Decompile the assembly (metadata + the 2 % of readable bodies)
dotnet tool install --global ilspycmd --version 8.2.0.7535
DOTNET_ROLL_FORWARD=LatestMajor ilspycmd -o /tmp/kadec "<app>/KeyAssort.exe"
grep -c "global::<Module>.Invoke(" /tmp/kadec/KeyAssort.decompiled.cs   # 5113

# 2. Confirm the stub is what is loaded at runtime (ClrMD 3.1.512801, net8.0)
#    attach to KeyAssort.exe, print module list and ClrMethod.GetILInfo() for
#    KeyAssort.Clustering.ClusteringHard

# 3. Confirm de4dot cannot decrypt (built from source, netcoreapp3.1)
dotnet build de4dot.netcore.sln -c Release -f netcoreapp3.1
DOTNET_ROLL_FORWARD=LatestMajor dotnet Release/netcoreapp3.1/de4dot.dll \
    KeyAssort.exe -o out.exe -v        # "Could not find 'Protect' assembly"

# 4. Baseline numbers
python -m pytest --collect-only -q     # 133 tests
python tools/bench_kap.py              # timings; full results in the stack-fit deliverable
```

Machine: Windows 11 10.0.26300, 12 logical cores, 16 GB RAM, Python 3.14.10,
.NET SDK 8.0.416, .NET Framework 4.8 (CLR 4.8.10009.0).
