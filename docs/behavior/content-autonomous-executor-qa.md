# Autonomous content executor: acceptance matrix

Reference: `vikna-apk/docs/keyword-research/brief-system/CONTENT-AUTONOMOUS-EXECUTOR-TZ.md`.
Baseline: `8330804`; this change adds the ribbon, saved-position overview, one
Chat Completions profile, durable batches with a token ledger, and the
server-side reading/brief/sections/self-check pipeline.

All checks below are synthetic: pytest fixtures build a throw-away `.kap`,
a sidecar and a fake reader/Chat transport. No live provider, real key,
publication, corpus migration or live project was used. Real Jina/LLM smoke was
**not run** and is not claimed.

## Commands actually run

```powershell
rtk proxy uv run ruff check src/keyassort tests/test_content_*.py tests/test_web.py
rtk proxy uv run pytest tests/test_content_authoring.py tests/test_content_batch.py `
  tests/test_content_llm.py tests/test_content_llm_store.py tests/test_content_secret.py `
  tests/test_content_tasks.py tests/test_content_artifacts.py tests/test_content_registry.py `
  tests/test_content_security.py tests/test_content_mcp.py `
  tests/test_positions.py tests/test_positions_dialog.py tests/test_positions_parity.py -q
rtk proxy uv run pytest -q          # full suite, live tee to tmp-full-suite.log
```

Targeted content/positions run: **161 tests collected, all passed** (two
consecutive runs). Full suite: **exit code 0** (one skip observed). One ribbon
HTML assertion was added while that run was already collecting; it passes in the
targeted run. The local pytest configuration prints no final summary line, so
the current total (905) is from `--collect-only`.

UI probe: local server on a copy of `tests/fixtures/positions/pos-oracle.kap`;
Playwright at 1280x900. Screenshots (outside the repository):
`ribbon-probe.png`, `positions-probe.png`, `copywriting-references-probe.png`,
`copywriting-auto-probe.png`.

## QA01–QA29

| ID | Result | Evidence |
|---|---|---|
| QA01 | **Independently verified** | Separate verifier agent on a read-only `git archive` of `8330804` plus a re-run on `c27bdda`: 46+22+5 and 41+8+5 tests passed; each of KA-CONTENT-01..05 reproduced with its own spot-checks. Gaps it named (partial/save_failed cancel race, replay-after-terminal, new-snapshot receipt, `/api/workspace/new`, wrong CSRF value, cross-site fetch) were checked independently and passed, but are still not in the repo suite |
| QA02 | Verified in UI + tests | Ribbon screenshot: “Позиции” and “Копирайтинг” visible, keyboard-focusable buttons; ribbon now wraps on narrow widths instead of clipping. `test_positions_dialog.py` asserts markup and readonly wiring |
| QA03 | Verified in UI | Both dialogs open on an empty registry with provider calls = 0 |
| QA04 | Verified in UI + tests | Overview showed 16 real saved rows, profile `CPS_1`, date `2026-12-03`; tests pin latest-measurement semantics, `0` = “not in TOP” (not first place), URL/date, offset, limit cap |
| QA05 | Verified | Bounded pager, server cap 200; loading/error/empty are distinct states and an error never renders as empty |
| QA06 | Verified | `test_positions.py`, `test_positions_dialog.py`, `test_positions_parity.py` pass; opening the overview issues GET only |
| QA07 | Verified | `test_llm_profile_round_trip_never_returns_a_secret`; profile JSON has `secret_ref` only, no key |
| QA08 | Verified | Profile validation tests: credentials URL, plain HTTP, query, private IP allowlist; redirects refused by transport |
| QA09 | Conservative bound, not a tokenizer | `capabilities.budgetAccounting = utf8-byte-upper-bound`; no paid counting request |
| QA10 | Verified | `test_start_rejects_a_newer_page_snapshot`, idempotent start test |
| QA11 | Verified | `test_partial_reading_never_registers_a_brief` |
| QA12 | Design guarantee | Source text is untrusted data; transport has no tools and prompts forbid instructions |
| QA13 | Verified | `test_foreign_evidence_quote_is_rejected` |
| QA14 | Verified | `test_brief_pipeline_registers_real_map_brief_and_self_check` (draft None, 7 calls) |
| QA15 | Verified by task tests | Draft without commission is blocked before start; commissioned draft starts sections |
| QA16 | Verified | `test_section_checkpoint_prevents_repeating_accepted_sections` |
| QA17 | Partial | Section checkpoint key now includes the evidence digest as well as brief/map/previous; a changed prompt version drops earlier checkpoints. No dedicated edit-then-resume test |
| QA18 | Partial | Self-check is registered and a failed check leaves the task `waiting_user`; outline queries pointing at a missing section and `excluded` without a reason are rejected. No dedicated foreign-artifact test |
| QA19 | Verified | `test_local_failure_pauses_page_and_continues` (A/C done, B paused, outcome `completed_with_limits`) |
| QA20 | Verified | `test_global_provider_failure_stops_the_batch` (auth error, next page stays pending) |
| QA21 | Verified | `TokenLedger` budget exhaustion test; runner pauses on zero remaining |
| QA22 | Verified | Ledger unknown keeps the reservation; restart guard marks in-flight authoring `unknown_delivery` |
| QA23 | Partial | Local-save paths do not call the provider; no simulated disk-failure test |
| QA24 | Verified by task tests | Pause/cancel handshake and in-flight authoring control tests |
| QA25 | Verified | Existing project-switch test from `8330804`; worker rebinds, late result stays in A |
| QA26 | Verified single-writer | Cross-batch page ownership and atomic ledger; web is the only writer, CLI/MCP are read-only |
| QA27 | Partial | CLI read commands and MCP read tools share services; no opt-in MCP mutations yet |
| QA28 | Partial | Existing export tests pass; no dedicated export-after-restart test |
| QA29 | Verified | Missing profile blocks autonomous start; completed artifacts remain readable |

## Known limitations

- One server process is assumed as the writer. Batch store and ledger use a real
  file lock, but task `Start` is not yet atomic across two independent server
  processes. CLI/MCP expose no mutations, so they cannot race the server.
- Token reservation uses a conservative UTF-8 byte bound plus the allowed output,
  not a provider tokenizer. It is labelled as such in `capabilities`.
- Local page pause is durable and frees the queue; global provider/auth/rate
  failures pause the batch and require an explicit resume.
- No automatic billable retry. Unknown delivery keeps the reservation.
- The outline/section output limits are clamped to the pinned profile
  `max_output_tokens`, so a small profile degrades to shorter sections instead
  of failing with `invalid_request`.
- Brief content is deliberately compact: it carries intent, sections,
  evidence, reads, assessments, query dispositions and limitations, but not the
  full research brief described in EX-04 (examples, entities, length rationale,
  product boundaries). Sections receive heading/intent/keys/evidence/previous.
- Deterministic self-check verifies structure (draft sections, brief text, map
  queries); it does not yet score answer-first style, repetition, links or
  invented prices.
- Reading checkpoints are keyed by body digest and prompt version; when either
  changes, the affected evidence is dropped instead of being reused.
- Real Chat Completions/Jina calls, publication and live-project migration were
  deliberately not executed.
