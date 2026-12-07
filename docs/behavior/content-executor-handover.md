# Handover: remaining CONTENT-AUTONOMOUS-EXECUTOR-TZ work

Repo: `keyassort-oss`. HEAD: **`a49baed`** (pushed to `origin/main`).
TZ: `vikna-apk/docs/keyword-research/brief-system/CONTENT-AUTONOMOUS-EXECUTOR-TZ.md`.
QA matrix with what is actually proven: `docs/behavior/content-autonomous-executor-qa.md`.

Read those two plus `C:\Users\Admin\.agents\skills\ponytail\SKILL.md` and
`C:\Users\Admin\.zcode\skills\rtk-workflow\SKILL.md` before touching code.

## Hard constraints (do not relax)

- Real system, no fake production path. Synthetic KAP + fake reader/Chat only for tests.
- **No paid provider calls, no new web searches, no publication, no live-corpus migration,
  no live runtime restart** without separate permission from the user.
- Never print, store or commit a raw API key. Secret only via `env:NAME` / `os:NAME`.
- Do not edit `vikna-apk/**`. Do not touch vendor `.kap` schema/crypto; sidecar only.
- Subagents do not commit; the coordinator commits.
- RTK prefix on shell; never `rtk grep` (use `rg`); after two quoting failures change approach;
  never run `apply_patch` through a shell.
- Targeted tests first; full suite only after targeted pass, teed to a log. Budget ~210s;
  on crash/hang find the stuck file instead of re-running everything.
- Comments: very short "caveman" Russian, object/action/property.

Useful commands:

```powershell
rtk proxy uv run pytest tests/test_content_*.py -q
rtk proxy uv run pytest tests/test_positions*.py tests/test_web.py -q
rtk proxy uv run pytest -q > tmp-suite.log 2>&1; echo EXIT:$?
rtk proxy uv run ruff check src/keyassort tests
rtk proxy node --check src/keyassort/web/static/<file>.js
```

## What is already done (do not redo)

- Independent QA01 acceptance of KA-CONTENT-01..05 — **passed**, done by a separate agent.
- Ribbon “Позиции” / “Копирайтинг”, bounded saved-position overview with pager, history link,
  readonly gating, narrow-width ribbon wrap.
- One nonsecret LLM profile + DPAPI/env secret reference + Chat Completions transport
  (typed errors, no redirects, private-host allowlist, bounded response).
- Durable batch store with cross-process file lock, ordered pages, one active page, token
  ledger (reserved/settled/unknown/violation), local-page pause vs global provider stop,
  batch runner inside `TaskWorker`.
- Authoring pipeline: chunked reading with checkpoints, evidence, outline/map, brief,
  commissioned sections, deterministic + LLM self-check, registration through
  `ArtifactService`.
- CLI read commands (`content batches|batch|llm-profile`) and MCP read tools.
- Artifact-failure and model-value hardening: output limits clamped to profile,
  `ArtifactError`/`ValueError` caught, evidence dropped on body change, prompt-version
  invalidation, evidence digest in section checkpoint, draft-commission check before reading.

## Remaining work, in priority order

### P1 — real functional gaps (TZ sections EX-02, EX-05, EX-06, BATCH-03)

1. **Truncated source is still marked complete.** `AuthoringPipeline.read_all()` never reads
   the source's `truncated` flag (`SourceStore` meta). A provider-truncated body becomes
   `complete=true`, which EX-02 forbids. Fix: read `meta.json` for the source version; if
   `truncated` is true, refuse to set complete and raise `AuthoringBlocked` with a reason.
   Also: an empty body currently sets complete with no assessment and then fails later at
   map registration — reject it early with a clear reason.

2. **Per-chunk assessments overwrite each other.** `state["assessments"][source_id]` is replaced
   by every chunk. EX-02 wants separate assessments per source that reflect the whole body.
   Fix: keep per-chunk entries and derive one aggregate per source (language, comparable,
   bodyStatus, relevance, usefulness, materialType, dependency), validating the other fields
   (`relevance`, `bodyStatus`, `usefulness`, `materialType`, `dependency`) instead of
   accepting anything.

3. **Section prompt lacks required inputs.** EX-05 requires: page language/type, product
   boundaries/prohibitions, volume range, and real evidence *fragments* (reopened blocks),
   not just short quotes. Fix `sections()` to include those, still bounded.

4. **Brief is too thin for EX-04.** Current brief has intent/format/sections/keys/evidence/
   limitations. Missing: page identity/URL/language, chosen source URLs with why useful,
   examples/entities, length rationale with sample and uncertainty, product boundaries,
   open questions, answer-first/style rules. Target ~150–300 readable lines; details and IDs
   stay in `map.json`. Do not put one giant line in the brief.

5. **Section structure check is text-only.** `sections()` accepts any non-empty text. EX-05
   requires a server check of structure and links before accepting a section (stray headings,
   required keys present, links resolvable). Add deterministic checks; a failing section must
   go to `waiting_user`, not be silently accepted.

6. **Self-check is presence-only.** `_deterministic_checks()` verifies that draft/sections/
   brief/queries exist. EX-06 asks for separate checks: answer-first, intent/lexical coverage,
   repetition, natural headings, invented prices/experience, artifact IDs. Add the cheap
   deterministic ones; keep the LLM self-check labelled as non-independent.
   Also: repaired artifacts must get new versions and a **new** self-check bound to the new
   `artifactVersionIds`; the old check must be invalidated.

7. **Key validation is too permissive.** `_validate_outline` tests keys against the
   concatenation of all row texts, so a "bigram" spanning two rows, or a long phrase, passes.
   EX-03 requires real unigrams/bigrams within one row. Fix per-row checks.

### P2 — adapter parity (TZ section 9, slice 6)

8. **CLI has no mutations.** Add `content task prepare|start|pause|cancel|resume|recover`,
   `content batch prepare|start|pause|cancel|resume`, `content llm-profile set` with the
   same service layer and the same guards (confirmed `plan_digest`, idempotency key,
   explicit `max_total_tokens`, explicit commission). No secret value in argv — accept only
   `env:NAME`/`os:NAME`.
9. **MCP mutations are opt-in and not implemented.** Keep read-only default. Add mutation
   tools behind an explicit per-project flag, refusing in readonly, with the same service
   calls. A read tool must never be enough to spend money.
10. **Cross-process `Start` is still not atomic.** Batch store and ledger use a real file
    lock; task `Start` does not. BATCH-04 requires it before CLI/MCP mutations ship.
    Two processes with one idempotency key must create one batch; different keys on a busy
    page must not start a second executor.

### P3 — test gaps QA matrix still marks Partial

11. QA02/QA04 browser screenshots after the Slice 1 changes (pager, history link, narrow
    width). Structural tests exist; a real browser pass does not.
12. QA05 large/error response rendering; QA17 edit-brief-then-resume; QA18 blocked or foreign
    `artifactVersionIds`; QA23 simulated local-save failure; QA28 export after restart.
13. QA12 prompt-injection fixture, QA13 foreign outline `evidenceIds`/row namespace,
    QA15 direct-pipeline draft-without-commission refusal, QA16 crash after durable section 2.

### P4 — documented limitations that stay unless re-scoped

- Token reservation is a conservative UTF-8 byte bound, not a provider tokenizer. It is
  labelled `budgetAccounting: utf8-byte-upper-bound` in capabilities. Do not claim a hard
  monetary cap.
- No automatic billable retry; unknown delivery keeps the reservation.
- Real Jina/LLM smoke, publication and live-corpus migration were never run.

## Definition of done for the next pass

- Targeted content + positions + web tests green, full suite green with a tee'd log.
- Each fixed item has a test that fails before the change.
- QA matrix updated with actual commands and results, plus explicit skips.
- One commit per logical slice, no subagent commits.
