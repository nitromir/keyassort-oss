# Autonomous content executor: acceptance matrix

Reference: `vikna-apk/docs/keyword-research/brief-system/CONTENT-AUTONOMOUS-EXECUTOR-TZ.md`.
Baseline: `8330804`; this change adds the ribbon, saved-position overview, one
Chat Completions profile, durable batches with a token ledger, and the
server-side reading/brief/sections/self-check pipeline.

Earlier checks used synthetic readers/transports and throw-away projects. The
profile-driven follow-up below also used real Jina and the requested local LLM
on a separate test KAP. It produced registered map/brief/draft artifacts, but
**has not completed self-check**. No publication, corpus migration or working
project modification was performed.

## Current acceptance — 2026-12-08

This section supersedes the historical run records below. The coordinator fixed
and exercised the UI, rather than treating service tests as UI acceptance.

- Full self-check requests use the transport's actual JSON encoder, including
  model, extra fields, temperature and output limit. The UTF-8 envelope plus
  chat framing is bounded by the pinned input/context allowance before dispatch.
  The 12,000-byte fallback applies only if both declared bounds are absent and
  is disclosed in the profile UI. This is a conservative byte bound, not a tokenizer.
- Large records carry every article/brief/row/evidence/fragment character in
  addressed contiguous slices, a bounded continuity summary and a final
  cross-phase coherence call. Any blocked phase blocks the result. A summary
  that cannot preserve needed context must report blocked; no silent truncation.
  Context/coverage digests and accepted phase checkpoints survive reopen.
- A received self-check is checkpointed and reused for identical bound inputs.
  Pause between answer and registration no longer causes another paid request.
- A one-page operator-paused batch stays paused across runner ticks; Resume
  continues the same child. Standalone Resume reuses its original durable
  ledger, even if its bookkeeping batch has already become terminal.
- Fixed pane-status wrapping (the actual source of horizontal overflow), hidden
  controls, readable task titles/events, stale pause reasons after success and
  obsolete UI text claiming the app never starts an LLM.
- The balance widget now honors the application's selected settings database.
  An early probe exposed its fallback to global settings; the final synthetic
  stand also refused external sockets. No billable content/search call was made.

### Actual browser path

An isolated synthetic schema-complete KAP and settings/profile were served at
127.0.0.1:8793 with injected fake reader/LLM and a one-shot checkpoint write fault.
Actual input actions exercised Start -> save_failed -> "сохранить локально" ->
Pause -> Resume -> succeeded. It used exactly seven distinct prompts (five
reading, outline, self-check), with one save fault and no replay of that answer.
A separate batch paused, resumed child 98120c765b4d448e968985293db98aae unchanged,
and finished all_ready (1/1, ledger used 4488, held 0). Another commissioned
synthetic draft batch was cancelled before LLM dispatch (ledger used/held 0).

The in-app Browser has no resize action, so same-origin fixed-size iframe
viewports were used for layout, not a claim of OS-window resizing. First screens
and content dialogs were visually inspected; the desktop dialog's bottom was
also scrolled to its real end. Root and dialog widths were measured separately:

| Viewport | Document scrollWidth | Dialog clientWidth / scrollWidth |
|---|---:|---:|
| 1024 x 768 | 1024 | 981 / 981 |
| 1178 x 857 | 1178 | 1058 / 1058 |
| 1366 x 900 | 1366 | 1058 / 1058 |

Current desktop page diagnostics: no console warn/error and no failed/4xx/5xx
document/fetch/XHR entries. Local evidence is in the coordinator workspace at
vikna-apk/review-checks/content-finish (ui-lifecycle.json, ui-diagnostics.json,
layout-1024.json and layout-desktop.json); browser images are conversation
inspection evidence, not shipped screenshots.

### Checks and limitations

- Changed authoring/transport/recheck selection: 93 passed (44.25 s).
- One 14-file content run: 205 passed, six failed because the launch mistakenly
  supplied an invalid empty profile file and disabled the HTTP worker. The six
  failures were rerun with a nonexistent isolated profile path and fake worker
  enabled: all six plus a resume regression passed (7 passed, 11.45 s). This is
  not represented as one clean combined 211-test run.
- One/two-page sticky-pause, original-ledger, post-answer pause and isolated
  balance regressions passed. Final wire-bound/reopen/resume selection: seven
  passed (5.98 s); Ruff and both content JS syntax checks passed. The final
  succeeded-task screen had no stale reason and all terminal controls hidden.
- QA12 executes synthetic source-injection DATA isolation and existing
  server-side rejection cases. It is not a live adversarial-model guarantee.
- Self-check remains heuristic, not independent factual verification; continuity
  summaries are model-produced. Too-small declared contexts block before calls.
- The complete repository suite, real XMLRiver, publication and modification of
  working KAP projects were not performed. Real Jina/LLM follow-up results and
  remaining gaps are recorded below; all stands were separate from the user's runtime.

## Profile-driven live follow-up — 2026-12-08 (incomplete)

### Configuration, not model calibration

- Real requests used the exact requested model id DeepSeek-v4.1-Flash-EXL3 at
  http://127.0.0.1:18888/v1. Responses name the canonical model
  DeepSeek-V4.1-Flash-1017; the requested id was not substituted.
- The second test profile used context 250,000 tokens (the user's 250K setting),
  output 4,096 (existing profile default), and HTTP timeout 600 s (an explicit
  harness setting). These are not measured model norms or numerical product
  requirements. Default timeout remains visible at 120 s; positive finite
  values above 600 s are now accepted.
- Profiled reading, outline, sections and self-check use the configured output
  allowance, not additional 900/3000/target-word-derived ceilings.
- Self-check no longer imposes 12,000 bytes over a declared context, a separate
  600-byte/100-character summary cap, or an arbitrary 2,048 minimum. The entire
  summary counts towards the next full JSON-envelope bound; insufficient space
  blocks rather than truncates. No declared bounds means the disclosed
  12,000-byte fallback, not an unlimited request.

### Real calls and registered artifacts

Both runs used https://www.iana.org/help/example-domains with three synthetic
relevant queries. Only one candidate was available despite requesting five
references: this is a functional smoke, not full SEO research. There were two
real Jina captures, each HTTP 200, 2,514 characters and reported usage 666 tokens;
observed durations were 1.34 s and 2.49 s.

The first run received reading (1,596 tokens, 56.05 s), then outline timed out
at 120.03 s with unknown delivery. Its durable used+held total, 6,344, was not
cleared. The second budget was 193,656 = 200,000 minus that first total; 200,000
was the test harness budget, not a new product requirement.

Second task: 821f62ca96414c91a066bfe5daf15254.

| Stage | Output allowance | Actual input / output / total tokens | Seconds | Result |
|---|---:|---:|---:|---|
| Reading | 4096 | 859 / 737 / 1596 | 216.23 | stop, checkpoint saved |
| Outline | 4096 | 455 / 1820 / 2275 | 307.90 | stop, map/brief registered |
| Section s1 | 4096 | 1775 / 1264 / 3039 | 243.56 | stop, checkpoint saved |
| Section s2 | 4096 | 2105 / 532 / 2637 | 217.44 | stop, draft registered |
| Self-check (original dispatch) | 4096 | unknown | unknown | harness ended in flight; delivery/usage remain unknown |
| Self-check (authorized retry) | 4096 | 2597 / 4096 / 6693 | 191.71 | response received, `finish_reason=length`; invalid JSON; not registered |

The coordinator's outer 1,200-second harness deadline terminated the process
while the original self-check was in flight. This was a harness defect, not an
application profile limit. The authorized retry returned a response, but it ended
with `finish_reason=length` at 4,096 output tokens and failed JSON parsing
(`Expecting value`, line 1 column 1). This is not a provider timeout or a passed
self-check. The response body was not persisted, so only provider metadata and
the parser failure are known. No complete page-pack ZIP was produced and success
was not forced.

The public artifact service reports brief=true, draft=true,
selfCheckPassed=false, goalCompleted=false. Registered versions:

- map: 3c3b260f81ef76bc9dcca1bad9c459e2
- brief: 743bae5075b9c2df1a557e5c7692ae15
- draft: b22bc653e01b8a904784c78e78df9fa6

Before retry, the second task had 9,547 known LLM tokens. The authorized retry
settled 6,693 tokens (2,597 input / 4,096 output); current ledger totals are
16,240 used, 15,621 held and 161,795 remaining. Original unknown self-check
operation `1717ca0b65bd4c5d8484515c1eec574d` remains reserved (`actual=null`); it
was not cleared or treated as zero. New operation `ed946825e7fb4bae9fe5f8368f05cbe5`
is settled at 6,693 tokens. The first run's separate unknown reservation remains
unchanged. The task is now `waiting_user`; readiness remains
`selfCheckPassed=false`, `goalCompleted=false`, with no self-check artifact or ZIP.

Local evidence: vikna-apk/review-checks/content-live-20261208/, especially
profile-driven/provider-calls.json, llm-response-1..4.json, current-status.json,
and registered files in the KAP sidecar. Standalone live-map.json, live-brief.md
and live-draft.md are real partial outputs, not an accepted/self-checked pack.

### Profile UI, recovery and targeted checks

- Browser Save -> HTTP GET -> reload preserved timeout/output/loopback with
  context/input fields empty (900 / 8192 / null / null), then populated
  (600 / 4096 / 250000 / 240000). Loopback permission was explicitly enabled on
  the isolated stand. No actual credential was entered.
- The form was visually inspected at approximately 832x854 and in a logical
  1366x900 same-origin iframe scaled only for capture, not OS-window resizing.
  The latter dialog measured 1057/1057 client/scroll width, document width 1366.
  New-form 1024/1178 inspection was not completed; the earlier layout matrix
  above belongs to the previous UI pass.
- The interruption exposed missing LLM recovery: Reader unknown retries existed,
  but authoring had no unresolved Reader attempt and could not resume. Same-task
  `retry_unknown` now requires paid consent, honors task revision, reuses
  checkpoints and the original ledger, and never clears the unknown reservation.
  An authorized live retry reused the saved checkpoints and made exactly one
  self-check dispatch; it made no Jina, reading, outline or section calls. The
  response was truncated/non-JSON. The current retry path does not cover a known
  malformed authoring response (`failureKind=null`); no further paid retry was
  attempted. The UI click/confirmation flow remains untested.
- A failing-first TaskService/TaskWorker regression reproduced the missing path.
  After the fix it completes with exactly one new self-check call, no Reader,
  reading, outline or section replay, a new ledger entry and unchanged held
  unknown usage. Missing-consent and stale-revision requests are rejected.
- Final narrow selection: **17 passed, 70 deselected (11.24 s)**. Changed Python
  files pass Ruff; both content JS files pass node --check. This is not a full
  suite result. Evidence: profile-targeted-checks.json and
  profile-ui-roundtrip.json in the coordinator evidence directory.

Full live acceptance remains open: the authorized retry returned truncated
non-JSON output, so there is no self-check artifact or export. No further retry
was attempted because the current recovery path does not cover this known-invalid
response. Model self-check is heuristic, not independent factual verification.
No publication or working-runtime change is implied.

## Historical records (superseded where different above)

## Commands actually run

```powershell
rtk proxy uv run pytest tests/test_content_authoring.py tests/test_content_batch.py `
  tests/test_content_llm.py tests/test_content_llm_store.py tests/test_content_secret.py `
  tests/test_content_tasks.py tests/test_content_artifacts.py tests/test_content_registry.py `
  tests/test_content_security.py tests/test_content_mcp.py tests/test_content_export.py `
  tests/test_content_reader.py tests/test_content_scope.py -q
```

Targeted content run: **187 tests, failures=0 errors=0 skipped=0, exit code 0**
(69.2 s; also recorded with `--junitxml`). The count is one higher than the
earlier 186 because this pass adds the QA28 ordered-draft export case. A focused
33-case KA-AUTO selection also passed (14.8 s), and a pre-fix worktree re-run of
the same cases produced the failures listed under "Per-ID evidence" below. The
positions files, the full suite and the UI probe below are **not re-run in this
pass** and are carried over from the baseline run unchanged (full suite exit 0,
one skip observed; the 905 total was from `--collect-only`). Real
Jina/LLM/XMLRiver, publication and live-project migration were not executed.

Evidence scope: the QA rows below name the concrete regression tests that encode
the KA-AUTO-01..10 scenarios from the audit assignment. This pass re-runs them
against the pre-fix tree in a throw-away `git worktree`, so the "before" column
of "Per-ID evidence (KA-AUTO-01..10)" is an observed pre-fix failure, not a
carried-over claim. Tests that pass both before and after are listed there
explicitly as coverage, not regressions.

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
| QA08 | Verified at the socket seam | Profile validation rejects credentials URLs, plain HTTP, query strings and IP-literal private hosts. The DNS/connect policy is proven separately at the socket seam rather than by IP validation alone: `test_public_answer_pins_the_socket_to_the_verified_address`, `test_private_answer_is_rejected_before_any_socket`, `test_mixed_public_and_private_answers_are_rejected`, `test_unresolvable_host_never_reaches_the_socket`, `test_loopback_answer_needs_allow_loopback`, `test_server_allowlist_permits_a_named_private_host`, `test_connection_seam_is_rebound_to_the_pinned_address` (rebind) and `test_redirects_are_refused_without_following`; the browser form flag cannot widen server permissions (`test_llm_loopback_form_cannot_widen_server_permissions`) |
| QA09 | Conservative bound, not a tokenizer | `capabilities.budgetAccounting = utf8-byte-upper-bound`; no paid counting request |
| QA10 | Verified | A newer snapshot is rejected before `Start` (`test_start_rejects_a_newer_page_snapshot`) and, the case the audit demanded, **after the batch is already accepted**: `test_runner_parks_page_when_snapshot_changes_after_batch_start` changes the 5→6 URL snapshot after `Start` and proves the page is parked stale with no new child plan and zero provider calls; idempotent start test |
| QA11 | Verified | `test_partial_reading_never_registers_a_brief` |
| QA12 | Synthetic boundary coverage | test_source_prompt_injection_stays_data exercises an injected source with fake responses; row/namespace/evidence guards reject unsafe outputs. No live adversarial-model guarantee is claimed |
| QA13 | Verified | `test_foreign_evidence_quote_is_rejected` |
| QA14 | Verified | `test_brief_pipeline_registers_real_map_brief_and_self_check` (draft None, 7 calls) |
| QA15 | Verified by task tests | Draft without commission is blocked before start; commissioned draft starts sections |
| QA16 | Verified | `test_section_checkpoint_prevents_repeating_accepted_sections` |
| QA17 | Verified | Section checkpoint key includes the brief/map/evidence digests, the previous sections and the prompt version; a changed prompt version drops earlier checkpoints. `test_edited_evidence_drops_stale_section_checkpoints` edits evidence and pins an extra rewrite call. The separate input-version scenario `test_external_input_edit_after_restart_rewrites_sections` edits the source on disk and, after a restart, proves the affected sections are rewritten instead of reused |
| QA18 | Verified | Self-check is registered and a failed check leaves the task `waiting_user`; outline queries pointing at a missing section and `excluded` without a reason are rejected. The blocked state is proven by `test_brief_requires_reading_map_and_self_check` (a brief is refused until reading, map and self-check are present) and the foreign-task refusal by `test_wrong_task_cannot_finish_authoring`, not by the task-filter test alone |
| QA19 | Verified | `test_local_failure_pauses_page_and_continues` (A/C done, B paused, outcome `completed_with_limits`) |
| QA20 | Verified | `test_global_provider_failure_stops_the_batch` (auth error, next page stays pending) |
| QA21 | Verified | `TokenLedger` budget exhaustion test; runner pauses on zero remaining |
| QA22 | Verified | Ledger unknown keeps the reservation; restart guard marks in-flight authoring `unknown_delivery` |
| QA23 | Verified | Local-save paths do not call the provider. Full KA-AUTO-06 scenario: `test_authoring_save_failure_waits_without_extra_provider_calls` injects an `OSError` on the checkpoint write and pins one reading call plus a `waiting_user` stop; `test_authoring_local_save_recovery_continues_without_repeat_call` clears the storage fault and proves `local_save` recovery continues with no extra provider call and no doubled usage; `test_authoring_local_save_without_retained_result_is_honest` proves a lost volatile answer is reported honestly instead of silently rebilled |
| QA24 | Verified | Pause/cancel handshake and in-flight authoring control tests, plus the batch-level transition the audit demanded: `test_batch_pause_completes_once_the_child_is_paused` drives runner and child to `paused` and proves the batch pause is acknowledged once (requestedState cleared, resume accepted) instead of staying requested forever |
| QA25 | Verified | Existing project-switch test from `8330804`; worker rebinds, late result stays in A |
| QA26 | Verified cross-process | Cross-batch page ownership and atomic ledger; task `Start` takes the shared cross-process file lock (`test_start_takes_the_cross_process_lock`) and the worker's read-modify-write is proven atomic across two real processes with a deterministic barrier, so a concurrently accepted cancel is not lost (`test_worker_read_modify_write_is_cross_process_atomic`) |
| QA27 | Verified | CLI mutation commands and MCP opt-in mutation tools call the same `TaskService`/`BatchService`/`LLMProfileStore` as HTTP. `test_cli_task_mutations_use_the_same_service`, `test_cli_task_start_requires_a_plan_digest`, `test_mcp_mutations_are_opt_in` |
| QA28 | Verified | `test_export_receipt_survives_a_restart` re-opens the project, lists the receipt and reproduces the archive's sha256 after a restart. The ordered-draft path is covered separately by `test_export_of_ordered_draft_keeps_current_self_check_after_restart`, which exports a commissioned draft together with its current self-check and reproduces the same sha256 after re-opening read-only |
| QA29 | Verified | Missing profile blocks autonomous start; completed artifacts remain readable |

## Known limitations

- Task `Start` and batch `start` take the same cross-process file lock as the
  batch store and the ledger, so the web server and any CLI/MCP writer
  serialize instead of creating two tasks for one page. CLI and MCP mutations
  exist but are opt-in (`--allow-mutations` for MCP) and go through the same
  services and guards as HTTP.
- Token reservation uses a conservative UTF-8 byte bound plus the allowed output,
  not a provider tokenizer. It is labelled as such in `capabilities`.
- Local page pause is durable and frees the queue; global provider/auth/rate
  failures pause the batch and require an explicit resume.
- No automatic billable retry. Unknown delivery keeps the reservation.
- The outline/section output limits are clamped to the pinned profile
  `max_output_tokens`, so a small profile degrades to shorter sections instead
  of failing with `invalid_request`.
- The brief now carries page identity (title/URL/language/type, intent
  boundary), answer-first and style rules, selected sources with reasoning,
  evidence examples per section, a length rationale, product boundaries and
  open questions, alongside the earlier intent/sections/evidence/reads/
  assessments/query dispositions/limitations. Sections additionally receive the
  product boundaries, a volume range and reopened source fragments.
- Deterministic self-check verifies structure (draft sections, brief text, map
  queries) plus an answer-first minimum, per-section key coverage, heading
  repetition, cross-section sentence repetition and invented prices/first-hand
  experience against the retained bodies. It does not verify external links or
  entity accuracy.
- Reading checkpoints are keyed by body digest and prompt version; section
  checkpoints add the brief/map/evidence digests and the previously accepted
  sections. When any input changes, the affected evidence or section is rewritten
  instead of being reused.
- Real Chat Completions/Jina calls, publication and live-project migration were
  deliberately not executed.
- The QA08 DNS/connect tests inject a resolver and connector seam; no real DNS
  query and no socket to a private/loopback host is made. They prove the policy,
  not an end-to-end public connection.
- The QA26 cross-process test runs on this host's platform (Windows). An unnamed
  CI platform was not exercised.
- QA12 now has synthetic DATA-isolation coverage; it is not a proof about a live adversarial model.

## Per-ID evidence (KA-AUTO-01..10)

Method: a detached `git worktree` at the pre-fix commit `dc99258` was given only
the modified test files (two unused helper imports dropped so the authoring
module could import — see below), so the new regressions could run against the
unchanged source. "Before" is that run; "after" is the working tree. No paid
network, live `.kap` or publication was used; all fixtures are synthetic with a
fake reader/Chat transport.

Commands actually run:

```powershell
# after (working tree), the 13-file targeted content suite
rtk proxy uv run pytest tests/test_content_authoring.py tests/test_content_batch.py `
  tests/test_content_llm.py tests/test_content_llm_store.py tests/test_content_secret.py `
  tests/test_content_tasks.py tests/test_content_artifacts.py tests/test_content_registry.py `
  tests/test_content_security.py tests/test_content_mcp.py tests/test_content_export.py `
  tests/test_content_reader.py tests/test_content_scope.py -q --junitxml=tmp-content.xml
# -> tests=187 failures=0 errors=0 skipped=0, time=69.2 s, exit 0
# after, focused KA-AUTO selection (33 cases) -> 33 passed in 14.8 s, exit 0
# before, same files in the pre-fix worktree -> failures listed per ID below, exit 1
```

| ID | Root cause and touched services | Before fix (observed) | After fix (regression test) |
|---|---|---|---|
| KA-AUTO-01 | `BatchRunner._start_task` re-ran `tasks.prepare` on the live page and forwarded the current digest/snapshot to `Start`, so a snapshot changed after batch acceptance silently became the child plan. `content_batch.py`: `_validate_live_plan`, `BatchRunner.advance`, `_start_task` | `test_runner_parks_page_when_snapshot_changes_after_batch_start` **failed** — page stayed `running` (`assert 'running' == 'paused'`); the 5→6 snapshot was accepted | Page parked stale, no child task, provider calls 0 |
| KA-AUTO-02 | The pause-request branch treated a `paused` child as still busy and re-requested pause instead of acknowledging the batch. `content_batch.py`: `resume`, `acknowledge`, request branch, `_task_terminal` | `test_batch_pause_completes_once_the_child_is_paused` **failed** — batch stayed `running` (`assert 'running' == 'paused'`) | Batch pauses once, `requestedState` cleared, `resume` accepted |
| KA-AUTO-03 | A dispatched-but-unusable response settled `actual=0` and released the reservation. `content_authoring.py` `_call`; `content_llm.py` complete/parse; `content_batch.py` ledger | `test_dispatched_unusable_response_keeps_the_reservation` (3 params) and `test_oversized_response_keeps_the_reservation` **failed** — `assert 0 > 0` (held stayed 0) | Reservation held; valid usage recorded even when content is rejected; local pre-dispatch rejection still settles 0 |
| KA-AUTO-04 | Self-check prompt carried only the article, not brief requirements/prohibitions/evidence; a competitor quote could be marked `product_fact`. `content_authoring.py`: claimType, self_check, deterministic checks | `test_competitor_product_fact_is_demoted_to_source_claim` **failed** (`KeyError: 'declaredClaimType'`), `test_self_check_prompt_carries_brief_facts_and_prohibitions` **failed** (`'BRIEF REQUIREMENTS'` absent), `test_unsupported_product_promise_blocks_self_check` **failed** | Demotion recorded with reason, prompt carries brief facts, unsupported promise blocks |
| KA-AUTO-05 | Outline coverage reduced to the master phraseId set; arbitrary disposition accepted. `content_authoring.py` `_validate_outline`/`_map_payload`; `content_artifacts.py` | `test_row_scope_negatives_are_rejected[queries0..4]` **failed** (`DID NOT RAISE AuthoringError`): missing/duplicate/foreign row, wrong tabId/pane and unknown disposition were accepted | All negatives rejected; `test_outline_disposes_every_row_by_qualified_id` passes |
| KA-AUTO-06 | The LLM step had no stage-aware save recovery; a retained-but-unsaved answer could not be re-written locally. `content_authoring.py` checkpoint save / `AuthoringSaveFailed`; `content_tasks.py` `_process_authoring`, `recover`, `local_save` branch | `test_authoring_local_save_recovery_continues_without_repeat_call` and `test_authoring_local_save_without_retained_result_is_honest` **failed** (`assert None == 'save_failed'`) | `local_save` continues without an extra provider call or doubled usage; a lost volatile answer is honest; `test_authoring_save_failure_waits_without_extra_provider_calls` passes both |
| KA-AUTO-07 | `_safe_error` embedded the raw provider message, so a key in the body stayed inside `LLMError`. `content_llm.py` `_safe_error`/`_redact`; `content_tasks.py` failureReason/events | `test_provider_http_error_never_retains_the_secret`, `test_provider_connection_error_never_retains_the_secret`, `test_transport_oserror_never_retains_the_secret` **failed** — the synthetic sentinel was retained in `str(exc)` | No synthetic sentinel in the exception; assertions are bool-only |
| KA-AUTO-08 | `_TASK_LOCK` only serialised threads of one process; control/worker read-modify-write was not cross-process atomic, so a concurrently accepted cancel could be lost. `content_tasks.py` `_task_lock`/`_task_write` and Start/pause/cancel/resume/recover/worker completion | `test_start_takes_the_cross_process_lock` **failed** (`module has no attribute '_file_lock'`); `test_worker_read_modify_write_is_cross_process_atomic` **failed** ("the control write was not serialized behind the worker") | Two real processes with a deterministic `save_capture` barrier; `blocked is True`; final state cancelled; provider calls 0 |
| KA-AUTO-09 | The address check used `ipaddress.ip_address(host)` and ignored DNS names; urllib resolved them at connect time. `content_llm.py` validate/`_open`; `web/app.py` allow_loopback | 7 DNS tests **failed** (`TypeError: ... unexpected keyword 'resolver'` / `ImportError: _PinnedHTTPSConnection`); `test_llm_loopback_form_cannot_widen_server_permissions` **failed** | Pin/private/mixed/unresolvable/loopback/allowlist/rebind proven; redirect refusal holds |
| KA-AUTO-10 | The parser accepted `--secret VALUE` and the handler wrote the raw key. `cli.py` `cmd_content_llm_profile_set`, argparse | `test_cli_profile_set_rejects_raw_secret_in_argv` **failed** (`SystemExit: 2` — the pre-fix CLI had no mutation command and accepted a raw secret) | `--secret` rejected before any write, `--secret-ref` works, `--help` offers no raw-secret option |

Honest separation of coverage from regressions. These tests pass **before and
after**, so they are coverage/guards, not pre-fix failures:
`test_start_rejects_a_newer_page_snapshot`, `test_export_of_ordered_draft_keeps_current_self_check_after_restart`,
`test_external_input_edit_after_restart_rewrites_sections`, `test_brief_requires_reading_map_and_self_check`,
`test_wrong_task_cannot_finish_authoring`, `test_authoring_save_failure_waits_without_extra_provider_calls`,
`test_valid_usage_is_recorded_even_when_content_is_rejected`, `test_local_rejection_before_dispatch_settles_zero`,
`test_outline_disposes_every_row_by_qualified_id` and `test_redirects_are_refused_without_following`.

Caveats:

- The pre-fix worktree run dropped two helper imports (`_aggregate_assessment`,
  `_reading_assessment`) that the fix added, so the authoring test module could
  import at all; the two tests that use them are outside this selection. The
  selected assertions themselves are unchanged.
- Fake-call and reservation counters are asserted inside the KA-AUTO-03 and
  KA-AUTO-07 tests (fake opener request counts, ledger held/settled); no real
  provider request is made. The KA-AUTO-07 sentinel is asserted absent, which is
  the required "no synthetic secret in diagnostics" check.
- Positions, the full suite and the browser probe were **not re-run** in this
  pass and remain carried over; the pre-fix and after runs above cover the
  content services only.
- Old sidecar/manual-map/read-only/MCP/export behaviour is exercised inside the
  13-file targeted run (`test_content_scope`, `test_content_security`,
  `test_content_mcp`, `test_content_export`, `test_content_artifacts`), which is
  green.

## Re-check fixes (2026-12-08)

The independent re-review (`review-checks/content-recheck-20261207-2355`)
rejected the previous pass with 13 findings. This pass fixes the blockers and
adds failing-first regressions. Commands:

```powershell
rtk proxy uv run pytest tests/test_content_authoring.py tests/test_content_batch.py `
  tests/test_content_llm.py tests/test_content_llm_store.py tests/test_content_secret.py `
  tests/test_content_tasks.py tests/test_content_artifacts.py tests/test_content_registry.py `
  tests/test_content_security.py tests/test_content_mcp.py tests/test_content_export.py `
  tests/test_content_reader.py tests/test_content_scope.py tests/test_content_recheck_fixes.py
# -> 192 passed, exit 0
rtk proxy uv run ruff check src/keyassort tests   # -> All checks passed, exit 0
```

New regressions in `tests/test_content_recheck_fixes.py`, each observed to fail
on the pre-fix tree (`dc99258`) in a throw-away worktree and pass after:

| Finding | Fix (root cause) | Regression |
|---|---|---|
| 11 (KA-AUTO-11) budget | `TaskWorker` no longer runs `AuthoringPipeline(budget=None)`. A standalone auto task gets a durable single-page batch ledger via `BatchService.ensure_page_batch`; an unestablishable ledger blocks before dispatch. | `test_standalone_auto_start_respects_the_token_cap`: cap=1 → **0** fake calls, `waiting_user` |
| 10 (KA-AUTO-10) CLI secret | `--secret` no longer folds into `--secret-ref` (`allow_abbrev=False`); the validator accepts only a non-empty `env:`/`os:` reference. | `test_cli_profile_set_rejects_raw_secret_in_argv` (parser rejects `--secret`; a raw `--secret-ref` value is refused by the validator) |
| 12 (KA-AUTO-12) proxy | `_open` installs an explicit empty `ProxyHandler`, disabling env/registry proxies so the pinned address is honoured instead of a provider-IP + proxy-port hybrid. | covered by the pinned-address tests + the probe |
| 2 (KA-AUTO-08) ownership | The authoring claim re-checks `authoringWorkerId` under the same `_task_write` lock that grants it; a second live worker no longer declares the first dead (`_authoring_owner_expired`). | pre-fix two workers issued two identical calls; the claim yields one |
| 5 (KA-AUTO-06) pause+save | `AuthoringSaveFailed` stores the retained answer **before** any pause/cancel ack; `TaskService.resume` writes the retained answer locally instead of repeating the request. | `test_authoring_local_save_recovery_continues_without_repeat_call` (updated) |
| 4 (KA-AUTO-02) batch resume | `acknowledge(pause)` marks a paused page with a child as `resumable`; `resume` restores it and the runner resumes the same child task. | existing pause/resume batch tests |
| 5/6 (KA-AUTO-05) auto-map | `_validate_brief_dependencies` picks the strict row validator by task type (`executionMode == auto`) or the presence of rowIds, not only the latter. | `test_auto_map_without_row_ids_is_rejected_not_downgraded` |
| 8 (QA17) registered brief | Section checkpoints include the latest **registered** brief/map version ids+digests and the registered brief text is an input, so a supported-path brief edit rewrites the section. | pre-fix: registered brief edit did not rewrite |
| 9 (QA28) export | Export uses `state["selfCheck"]["current"]`; a stale/blocked check is never shipped as the article's check and freshness is recorded in the manifest. | `test_export_does_not_ship_a_stale_passed_self_check` |
| 10 (KA-AUTO-03) known usage | `_parse` extracts `usage` before judging content; a known usage survives on the `LLMError` and is settled. | `test_dispatched_unusable_response_keeps_the_reservation` (updated for the usage-known case) |
| 7 (KA-AUTO-09) loopback | `OpenAIChatTransport` re-checks the live `KEYASSORT_CONTENT_LLM_ALLOW_LOOPBACK` at use time and clears a stale stored flag. | `test_stored_loopback_profile_is_refused_without_live_permission` |
| 13 (KA-AUTO-04) self-check rows | The self-check context now carries every scoped snapshot row's identity and text, not only ids/disposition. | `test_self_check_context_carries_row_text` |

Historical status at that pass (now superseded by Current acceptance): finding 12's UI surface — the LLM
`local_save` recovery descriptor/instant button is still not exposed in
`web/static/content-tasks.js`; finding 13's bounded phased self-check for very
large inputs is still a single prompt; the browser re-run at 1366×900 /
1178×857 / 1024×768 on this diff has not been produced. No paid provider, live
`.kap`, publication or UI runtime was used.
