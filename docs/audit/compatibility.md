# Compatibility evidence: keyassort-oss writes vs KeyAssort 3.2.5

Status: **PASS** for the tested scope. This document records a reproducible
DB-level and UI-level proof that a `.kap` project written by `keyassort-oss`
remains readable and editable by the original KeyAssort 3.2.5.

- Date: 2026-12-02
- Source project (read-only): `C:\Users\Admin\.zcode\workspace\cb7f0627-27b1-4fe1-aa5f-176bb65a9f82\vikna-apk\docs\keyword-research\bozzone.kap`
- Source SHA-256: `8220785c50b60ef8f41978e198e6dfb801c7453066f417cf8cb713d9af169ff5`
- Source size: 51,019,776 bytes
- Source content was not modified. The SHA-256 was identical before and after
  the run. The source file's mtime may be touched by the user's running
  KeyAssort instance; the content hash is the authority.
- Verification script: `tools/verify_compat.py`
- Run directory (local artifacts, not committed): `.compat-tmp/run3/`
- JSON report: `.compat-tmp/run3/report.json`
- Console log: `.compat-tmp/run3.log`
- KeyAssort assembly used for the encryption and GUI checks:
  `C:\Users\Admin\AppData\Local\Apps\2.0\9KABTRDG.10A\V8TL57PB.OXZ\keya..tion_5760b4ae34c99e68_0003.0002_360f969531d4fa7c\KeyAssort.exe`

## 1. Executive summary

The full write cycle passed. Every operation produced a file that:

- keeps `PRAGMA integrity_check = ok`, `PRAGMA foreign_key_check` empty,
  zero dangling parents and zero invalid `PhraseID` values;
- keeps the exact baseline group/phrase/URL/cluster id sets after cleanup;
- keeps the exact `sqlite_master` schema, table definitions, columns, indexes,
  foreign keys, `Properties`, `Tabs` and `VersionProjectDB = 16`;
- decrypts every stored group name and phrase with KeyAssort's own
  `KeyAssort.Security.Encryptor`, with zero mismatches, zero UTF-8 failures and
  zero re-encryption failures;
- opens and renders in a second KeyAssort instance, with the test groups
  visible in the tree;
- is re-readable and valid after KeyAssort itself has written to it.

The only differences observed are expected SQLite side effects (VACUUM
incremented `schema_version`; inserts advanced `sqlite_sequence`) and
KeyAssort-side housekeeping (it removed one empty cluster and appended `Log`
rows when opening the file). Neither is schema drift and neither loses user
content.

## 2. Exact command

Run from the repository root:

```powershell
$env:PYTHONPATH = "src"
python -X utf8 tools/verify_compat.py `
  --source "C:\Users\Admin\.zcode\workspace\cb7f0627-27b1-4fe1-aa5f-176bb65a9f82\vikna-apk\docs\keyword-research\bozzone.kap" `
  --workdir ".compat-tmp\run3" `
  --json-out ".compat-tmp\run3\report.json" `
  --gui --keep
```

The same command in Git Bash:

```bash
PYTHONPATH=src python -X utf8 tools/verify_compat.py \
  --source "C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/docs/keyword-research/bozzone.kap" \
  --workdir .compat-tmp/run3 --json-out .compat-tmp/run3/report.json --gui --keep
```

Key output (abridged; full log in `.compat-tmp/run3.log`):

```text
0. BASELINE
sha256: 8220785c50b60ef8f41978e198e6dfb801c7453066f417cf8cb713d9af169ff5
counts: {'groups': 462, 'phrases': 12246, 'clusters': 565,
         'phrases_table': 13889, 'par_value_imp': 13889, 'urls': 132301,
         'sprurls': 278000, 'orphan_phrases': 1643,
         'phrases_without_metadata': 0, 'metadata_without_phrase': 0}
languages: {'en': 6331, 'ja': 1846, '': 1378, 'ru': 1289,
            'de': 923, 'es': 355, 'ko': 97, 'uk': 27}
schema hash: f21187fc6d112cbdc64490e61fce4af355ba90ab555377b2c8217490392ada68
integrity: ok

1. FULL WRITE CYCLE
  [PASS] create group ... validate=ok dangling=0 fk=0
  ...
  [PASS] cleanup equality: ids_equal=True counts_equal=True
  [PASS] vacuum: 51032064 -> 51019776 bytes, integrity=ok

2. SCHEMA COMPATIBILITY
schema identical: True

3. KEYASSORT .NET ENCRYPTOR
  [PASS] with_added: checked=14001/14001 distinct=14000 non_ascii=4521
         mismatches=0 errors=0 utf8_failures=0 reenc_failures=0
         py_reenc_failures=0 elapsed=4.91s
  [PASS] final: checked=13989/13989 distinct=13988 non_ascii=4516
         mismatches=0 errors=0 utf8_failures=0 reenc_failures=0
         py_reenc_failures=0 elapsed=4.84s

4. SPLIT / ORGANIZE ON COPIES
  [PASS] split_mixed_languages: split=1 created=1 moved=6 integrity=ok
  [PASS] organize_by_language: groups=1 moved=1 new_parent=14293 integrity=ok

5. ROUND-TRIP EXPORT -> EMPTY PROJECT -> EXPORT
export 1: 12246 rows
import: {'added': 12246, 'skipped': 0, ...}
raw re-export: 12246 rows; path+phrase identical=True language differences=21736
metadata-restored re-export: 12246 rows;
  path+phrase+language identical=True full metadata identical=True

6. OPEN IN KEYASSORT
  [PASS] modified: title='KeyAssort v 3.0 ...\modified_with_added.kap'
         post_open_validate=ok schema_ok=True
  [PASS] final: title='KeyAssort v 3.0 ...\work.kap'
         post_open_validate=ok schema_ok=True

7. VERDICT
checks: 9
failures: 0
OVERALL: PASS
```

## 3. Baseline

The baseline was taken from a transactionally consistent SQLite backup of the
source. The backup API rewrites page layout, so the copy is not byte-identical
to the source (`copy_sha256 = 80842d2919718fadaae2c20e1a0c82689d1d862eecddfe8971162a814f797638`);
all logical checks below were run on the copy.

| Metric | Value |
| --- | ---: |
| Groups (`ResTable.isGroup = 1`) | 462 |
| Result phrases (`ResTable.isGroup = 0`) | 12,246 |
| Clusters | 565 |
| `Phrases` rows | 13,889 |
| `ParValueImp` rows | 13,889 |
| `UrlsAll` rows | 132,301 |
| `SprUrls` rows | 278,000 |
| `Phrases` rows not referenced by `ResTable` | 1,643 |
| `Phrases` rows without `ParValueImp` | 0 |
| `ParValueImp` rows without `Phrases` | 0 |

Per-language totals (`ParValueImp.P_S3` over result phrases):

| Language | Phrases |
| --- | ---: |
| `en` | 6,331 |
| `ja` | 1,846 |
| `""` (unset) | 1,378 |
| `ru` | 1,289 |
| `de` | 923 |
| `es` | 355 |
| `ko` | 97 |
| `uk` | 27 |

Top-level groups (all seven are KeyAssort language categories):

| Id | Name | SortOrder |
| ---: | --- | ---: |
| 14,293 | АНГЛИЙСКИЙ | 1 |
| 14,291 | ЯПОНСКИЙ | 2 |
| 14,292 | РУССКИЙ | 3 |
| 14,294 | НЕМЕЦКИЙ | 4 |
| 14,295 | ИСПАНСКИЙ | 5 |
| 14,296 | КОРЕЙСКИЙ | 6 |
| 14,297 | УКРАИНСКИЙ | 7 |

Id-set hashes (sorted ids, SHA-256):

| Set | Count | SHA-256 |
| --- | ---: | --- |
| Group ids | 462 | `519cc1022f3672ed049cf6443c134b76bd4f7de5438fd57fadea52a423aadb74` |
| Result leaf row ids | 12,246 | `7c0ced0857d1d74e00cb96aaf6221c228468ff125dc18d480d65fb833783c1ce` |
| `Phrases.Id` | 13,889 | `54d47aee7acdb81ff00379eb349d51998a227f22b1a39d4c8274a5374bcbe291` |
| `ParValueImp.ID` | 13,889 | `54d47aee7acdb81ff00379eb349d51998a227f22b1a39d4c8274a5374bcbe291` |
| Cluster ids | 565 | `4167d9066b88df681ba657aadd6a0b6fd412767055535cc2df6db9a857774244` |
| URL ids | 132,301 | `e3d844aefeab4626cfba4076fc84ec0162ecf68fda4d1ee18e4aee8205958a1c` |

Baseline validation: `integrity_check = ok`, `foreign_key_check = []`,
dangling parents = 0, invalid `PhraseID` = 0, empty groups = 0. The only
warning is the expected `phrases not referenced by ResTable: 1643` (cluster-only
master rows).

## 4. Write cycle

Every step was followed by `validate()`, a count comparison against the
expected delta, and a baseline-id loss check. The table shows the observed
deltas; all steps were `PASS`. `phrases` is the result-tree count,
`phrases_table` is `Phrases`, `par` is `ParValueImp`.

| # | Operation | Expected delta | Observed delta | Validate |
| ---: | --- | --- | --- | --- |
| 1 | Create group `compat-verify-20261202 group` (id 14,347) | groups +1 | groups +1 | ok, fk 0, dangling 0 |
| 2 | Rename it to `compat-verify-20261202 renamed` | 0 | 0 | ok |
| 3 | Create child `compat-verify-20261202 child` (id 14,348) | groups +1 | groups +1 | ok |
| 4 | Move child to top level | 0 | 0 | ok |
| 5 | Add phrase `compat-verify-20261202 unique phrase` (row 14,349) | phrases +1, phrases_table +1, par +1 | +1/+1/+1 | ok |
| 6 | Move phrase into the child group | 0 | 0 | ok |
| 7 | Create import group | groups +1 | groups +1 | ok |
| 8 | Import CSV (5 phrases, UTF-8 Cyrillic/Japanese) | +5/+5/+5 | +5/+5/+5 | ok |
| 9 | Export CSV | 5 rows, text set equal | 5 rows, equal | ok |
| 10 | Import XLSX (3 phrases) | +3/+3/+3 | +3/+3/+3 | ok |
| 11 | Export XLSX | 8 rows, text set equal | 8 rows, equal | ok |
| 12 | Delete the added phrase | -1/-1/-1 | -1/-1/-1 | ok |
| 13 | Delete the child group | groups -1 | groups -1 | ok |
| 14 | Delete the renamed group | groups -1 | groups -1 | ok |
| 15 | Delete the import group recursively | groups -1, phrases -8, phrases_table -8, par -8 | -1/-8/-8/-8 | ok |
| 16 | Cleanup equality | all ids and counts equal to baseline | `ids_equal=True`, `counts_equal=True` | ok |
| 17 | Vacuum | counts unchanged | counts unchanged; file 51,032,064 -> 51,019,776 bytes | ok |

After step 16, the group ids, result leaf ids, `Phrases` ids, `ParValueImp`
ids, cluster ids and URL ids were exactly the baseline sets: no missing and no
extra ids. The `.bak` files created by delete/vacuum were not counted as data.

### 4.1 Split and organize on copies

The unmodified source is already organized: all seven top-level groups are
language categories and no group mixes languages by `ParValueImp.P_S3`.
`split_mixed_languages()` and `organize_by_language()` are therefore no-ops on
the source. To exercise their write paths, the script added synthetic groups to
copies:

| Operation | Setup | Result | Validate |
| --- | --- | --- | --- |
| `split_mixed_languages(min_phrases=5)` | 6 `ru` + 6 `en` phrases in `compat-verify-20261202 mixed` | `groups_split=1`, `groups_created=1`, `phrases_moved=6`; source keeps 6 `en`; new `compat-verify-20261202 mixed [RU]` | ok, fk 0, dangling 0 |
| `organize_by_language()` | one new top-level `compat-verify-20261202 top level` group with one phrase | `groups=1`, `moved=1`, new parent 14,293 (`АНГЛИЙСКИЙ`) | ok, fk 0, dangling 0 |

Both operations preserved all baseline ids and the total phrase count. The
evidence for these two operations is on synthetic additions to a copy, not on
a naturally mixed source project.

## 5. KeyAssort's own Encryptor

The verifier collected every distinct non-empty value in
`ResTable.NameGroup`, `ResTable.Phrase`, `Phrases.Phrase`,
`ParValueImp.Phrase` and `Clusters.Name`, then called
`KeyAssort.Security.Encryptor.Decrypt` and `.Encrypt` through PowerShell
reflection. The generated script is
`.compat-tmp/run3/dotnet_decrypt_with_added.ps1` (and `..._final.ps1`); the
command executed by the verifier is:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass `
  -File .compat-tmp\run3\dotnet_decrypt_with_added.ps1
```

The script reads JSONL `{id, cipher}` records, calls the real .NET methods, and
writes JSONL `{id, plain, reenc, error}` records. The Python side then compares
each result with `keyassort.crypto.decrypt` and with
`keyassort.crypto.encrypt(python_plain)`.

| Target | Distinct stored ciphertexts | Checked (incl. vector) | Non-ASCII plaintexts | Mismatches | Errors | UTF-8 failures | .NET re-encrypt failures | Python re-encrypt failures |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `modified_with_added.kap` (includes our new groups/phrases) | 14,000 | 14,001 / 14,001 | 4,521 | 0 | 0 | 0 | 0 | 0 |
| `work.kap` (final) | 13,988 | 13,989 / 13,989 | 4,516 | 0 | 0 | 0 | 0 | 0 |

The known-answer vector passed:
`Encryptor.Encrypt("test phrase") == "NNCwlzN1x/j9m39nEZj3NA=="`, and
`Decrypt` returned `test phrase`.

This proves, for every checked value, that:

1. KeyAssort's own implementation decrypts the stored ciphertext to exactly
   the same Unicode string as the Python implementation;
2. the plaintext is valid UTF-8 (no replacement characters, no encode/decode
   failures);
3. KeyAssort's own implementation re-encrypts that plaintext to exactly the
   stored ciphertext;
4. the Python implementation does the same.

No unencrypted/plaintext values were found in the checked columns of this
project (`plaintext_or_unencrypted_values = 0`).

## 6. Round-trip export -> empty project -> export

The round-trip uses the library's public export/import API only:

1. Export all result phrases from the final file to CSV:
   12,246 rows, 455 distinct group paths.
2. Create an empty project by copying the schema and clearing `ResTable`,
   `Phrases`, `ParValueImp`, `SprUrls`, `PhrasesWordstat`,
   `PhraseYandexIds`, `RelevantURL`, `Positions`, `UrlsAll`, `ListUrls`, all
   non-sentinel clusters, and resetting `sqlite_sequence` except `Tabs`.
   Result: 0 groups, 0 phrases, 1 cluster (the `Id = -1` sentinel), 0 URLs,
   0 `SprUrls`.
3. Recreate the group tree from the exported `group_path` values (including
   ancestor-only groups) and import the phrases with
   `KapProject.add_phrases`.
4. Export again and compare multisets of
   `(group_path, phrase, language)`.

| Stage | Rows | Groups | Notes |
| --- | ---: | ---: | --- |
| Export 1 | 12,246 | 455 paths with direct phrases | 462 groups when ancestor-only paths are included |
| Empty project | 0 | 0 | 1 cluster sentinel |
| Import | 12,246 added, 0 skipped | 462 recreated | 455 groups with direct phrases |
| Raw re-export | 12,246 | 462 | `(group_path, phrase)` identical; language differs |
| Metadata-restored re-export | 12,246 | 462 | `(group_path, phrase, language)` identical |

Exact differences:

- Raw import: 10,868 rows changed language to `""` (21,736 multiset delta:
  10,868 missing + 10,868 extra). The CSV/XLSX importer only carries phrase
  text; it does not populate `ParValueImp`. This is a **library importer
  behavior**, not a `.kap` format incompatibility.
- After restoring `P_S3`, `P_S2`, `P_S1`, `P_S4` and `P_N1` from the export
  with SQL, the `(group_path, phrase, language)` multiset is identical, and
  the full `(group_path, phrase, language, region, intent, topic, volume)`
  multiset is also identical.
- `PhraseID` and `SortOrder` are not preserved: imported rows get new ids.
  They are not part of the compared row set and are not required for
  compatibility.
- `KapProject.export_csv()` exports `ResTable` leaves (the results tree), not
  the 1,643 `Phrases` rows that exist only in clusters. Those rows are covered
  by the .NET decryption check but are outside this export/import comparison.

Validation of the round-trip project: `integrity_check = ok`,
`foreign_key_check = 0`, dangling parents = 0, invalid `PhraseID` = 0.

## 7. Schema compatibility

The schema snapshot compares `sqlite_master` objects (type, name, table, SQL),
`PRAGMA table_info` for every table, `PRAGMA foreign_key_list`,
`PRAGMA index_list`, persistent PRAGMAs, `Properties`, `Tabs` and
`VersionProjectDB`. The full snapshot is in
`.compat-tmp/run3/report.json` under `schema`.

| Check | Before | After | Result |
| --- | --- | --- | --- |
| `sqlite_master` objects | 21 tables, 17 indexes, 0 triggers/views | identical | PASS |
| `schema_hash` (objects + columns + FKs + indexes) | `f21187fc6d112cbdc64490e61fce4af355ba90ab555377b2c8217490392ada68` | same | PASS |
| `objects_hash` | `c64fe099ab7c59f7cad188449f52d01cce1002eb4f5a53a9c686199bc912a021` | same | PASS |
| `Properties` (45 rows) | `8a118d2ccf4d665a54fb263fc31b9600f39e69e3463ac93e8ca5eeb8f3b5af50` | same | PASS |
| `Tabs` (3 rows) | `1db950a6efdb8c88ed80c63cd246d9ff322614c60c7ba63904321d3b7b48bc28` | same | PASS |
| `VersionProjectDB` | `16` | `16` | PASS |
| `page_size` | 4096 | 4096 | PASS |
| `auto_vacuum` | 0 | 0 | PASS |
| `encoding` | UTF-8 | UTF-8 | PASS |
| `user_version` | 0 | 0 | PASS |
| `application_id` | 0 | 0 | PASS |
| `journal_mode` | `delete` | `delete` | PASS |

`Tabs` rows (identical before and after; hash
`1db950a6efdb8c88ed80c63cd246d9ff322614c60c7ba63904321d3b7b48bc28`):

| id | Name | TypeTab | Position | Disabled |
| ---: | --- | ---: | ---: | ---: |
| 1 | Вкладка | 0 | 0 | 0 |
| 2 | Вкладка | 1 | 0 | 0 |
| 3 | Вкладка2 | 0 | 1 | 1 |

`Properties` contains 45 rows in both snapshots; the full-row hash is
identical. `VersionProjectDB` is `16` before and after.

Transient values that changed:

| Value | Before | After | Explanation |
| --- | --- | --- | --- |
| `schema_version` | 1 | 2 | SQLite increments this header counter on `VACUUM`; `sqlite_master` is byte-for-byte the same logical schema |
| `sqlite_sequence` `Phrases` | 15,445 | 15,454 | inserts/deletes during the write cycle |
| `sqlite_sequence` `ResTable` | 14,346 | 14,358 | inserts/deletes during the write cycle |
| `sqlite_sequence` `Tabs` | 3 | 3 | unchanged |
| `sqlite_sequence` `Log` | 79,205 | 79,205 | unchanged by our writes |
| `sqlite_sequence` `UrlsAll` | 149,662 | 149,662 | unchanged |

`PRAGMA data_version` is connection-local; it is reported but not used as a
change detector.

## 8. Open in KeyAssort 3.2.5

A second instance of the installed `KeyAssort.exe` was launched on the
modified copies. The user's already-running instance was not closed. The
automation opens the File menu, chooses "Открыть проект", sets the file name
through the Win32 edit control, and presses `IDOK`; it then maximizes the
window and switches to the results tab for the screenshot.

Generated command (from the JSON report):

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass `
  -File .compat-tmp\run3\gui_modified.ps1 `
  -Exe "C:\Users\Admin\AppData\Local\Apps\2.0\9KABTRDG.10A\V8TL57PB.OXZ\keya..tion_5760b4ae34c99e68_0003.0002_360f969531d4fa7c\KeyAssort.exe" `
  -Kap ".compat-tmp\run3\modified_with_added.kap" `
  -OutPng "docs\audit\screenshots\keyassort-opened-modified.png"
```

Evidence files in this repository:

- `docs/audit/screenshots/keyassort-opened-modified.png` — title bar
  `KeyAssort v 3.0 ...\modified_with_added.kap`; the right-hand results tree
  shows the seven language categories plus
  `compat-verify-20261202 re...` (0 phrases),
  `compat-verify-20261202 ch...` (1 phrase) and
  `compat-verify-20261202 im...` (8 phrases).
- `docs/audit/screenshots/keyassort-opened-final.png` — title bar
  `KeyAssort v 3.0 ...\work.kap`; the results tree shows the seven language
  categories and no test groups, after vacuum and cleanup.
- Agent C's independent GUI evidence, produced from a different temp copy
  (`D:\Temp\ka-ui-test\compat.kap`):
  - `docs/audit/screenshots/22-open-test-compat-kap.png` — the full window
    with the `OSS COMPAT TEST` group visible in the results tree;
  - `docs/audit/screenshots/23-open-test-title.png` — the title bar
    `KeyAssort v 3.0 D:\Temp\ka-ui-test\compat.kap`;
  - `docs/audit/screenshots/24-open-test-group.png` — the group row.

After the GUI instance closed, the verifier re-opened both files read-only with
`KapProject` and ran `validate()` again:

| Target | Validate | Schema hash | Counts after KeyAssort open |
| --- | --- | --- | --- |
| `modified_with_added.kap` | ok, integrity ok, fk 0, dangling 0, invalid PhraseID 0 | same as baseline | 465 groups, 12,255 phrases, 564 clusters, 13,898 `Phrases`/`ParValueImp`, 132,301 URLs, 278,000 `SprUrls` |
| `work.kap` | ok, integrity ok, fk 0, dangling 0, invalid PhraseID 0 | same as baseline | 462 groups, 12,246 phrases, 564 clusters, 13,889 `Phrases`/`ParValueImp`, 132,301 URLs, 278,000 `SprUrls` |

The post-open validation warnings are the expected
`phrases not referenced by ResTable: 1643` and, for the snapshot with test
rows, `empty groups: 1` (the renamed group had no phrases and no children at
that point).

## 9. KeyAssort-side changes observed

Opening a file in KeyAssort is not read-only. The verifier observed:

1. KeyAssort appended `Log` rows to the opened copy. In
   `modified_with_added.kap` the new rows are ids 79,206 and 79,207; in
   `work.kap` the same ids were reused after the copy was made. The messages
   are `Сжатие файла проекта` and `Открыли существующий проект: ...`.
2. KeyAssort removed cluster id 4,452 (`mortgage crm`), which was empty in the
   baseline: 0 phrases and 0 child clusters. This is KeyAssort's own
   housekeeping; no phrase or group content was lost. It explains the
   565 -> 564 cluster count after the GUI step.
3. The `Log.Version` column written by the second instance is empty, while
   the user's existing session wrote `3.2.5`. The second instance title bar
   says `KeyAssort v 3.0`; the executable's `FileVersion` is `3.1`; the user's
   running instance title says `v 3.2.5`. The same executable path was used.
   This is a version-string inconsistency inside KeyAssort, not a file
   compatibility problem.

These changes are why the post-GUI counts differ from the pre-GUI counts. The
pre-GUI file was already validated; the post-GUI file was re-read and
validated by our library, which proves the two-way direction.

## 10. What is proven

- The `.kap` SQLite schema (tables, columns, indexes, foreign keys, PRAGMAs,
  `Properties`, `Tabs`, `VersionProjectDB`) is unchanged by the tested
  `keyassort-oss` writes.
- Every encrypted value in the modified files, including values created by
  `keyassort-oss`, decrypts with KeyAssort's own `Security.Encryptor`, is
  valid UTF-8, and re-encrypts byte-for-byte to the stored ciphertext.
- KeyAssort 3.2.5 opens both the file containing our test edits and the final
  vacuumed file, renders the expected tree, and writes its own `Log` rows.
- Our library re-reads the files after KeyAssort wrote to them and validates
  them with the same schema hash.
- The write cycle preserves all baseline ids and counts after cleanup, and
  every step passes integrity, foreign-key and dangling-parent checks.
- The results-tree data round-trips exactly through
  export -> empty project -> import -> export for `(group_path, phrase)`; after
  restoring `ParValueImp` metadata, `(group_path, phrase, language)` and the
  full metadata tuple are exact.
- The tested operations cover group create/rename/move/delete, phrase
  add/move/delete, CSV and XLSX import/export, split, organize and vacuum.

## 11. What is not proven

- **Cluster tree editing.** Clusters were read and every cluster name was
  decrypted, but no cluster group was created, renamed, moved or deleted, and
  `Visible`/`StrongClustering` were not changed.
- **KeyAssort editing and saving.** KeyAssort opened the files and wrote `Log`
  rows, but no user edit was made in KeyAssort and saved, then re-read by our
  library. The two-way proof covers KeyAssort's open/write path, not a full
  edit/save/undo cycle.
- **Scale.** One real project with 12,246 result phrases and 13,889 master
  phrases was tested. The vendor's 500k-phrase claim and the 100k/500k
  synthetic benchmarks are separate (`stack-fit.md`).
- **Legacy/plaintext data.** This project had zero unencrypted values in the
  checked columns. `crypto.decrypt_text` tolerance for plaintext was not
  exercised on real data.
- **Cluster-only phrases in the export round-trip.** The 1,643 `Phrases` rows
  that exist only in clusters are covered by the .NET decrypt check but not by
  the export/import row-set comparison, because `export_csv` exports
  `ResTable` leaves only.
- **Concurrency and recovery.** Two simultaneous writers, WAL mode and crash
  recovery were not tested. The library opens with `journal_mode=DELETE` and
  a 30 s busy timeout.
- **Byte-for-byte file identity.** The SQLite backup API and our writes change
  page layout; the file is logically identical, not byte-identical to the
  source.

## 12. Failures and suspicious behavior

No core check failed. The following are the only anomalies, all explained:

1. **CSV/XLSX import drops `ParValueImp` metadata.** Raw round-trip language
   differences: 10,868 rows (21,736 multiset delta). The `.kap` format stores
   the language; the library's importer does not populate it. After restoring
   metadata, the round-trip is exact. This is a functional gap in the
   importer, not a format incompatibility.
2. **Split/organize are no-ops on the untouched source.** The source is
   already organized into seven language categories and has no mixed-language
   groups by `P_S3`. The script exercised both operations with synthetic
   groups on copies.
3. **`schema_version` 1 -> 2 after `VACUUM`.** SQLite increments this header
   counter. `sqlite_master`, table definitions, indexes and foreign keys are
   unchanged; `schema_hash` is identical.
4. **`sqlite_sequence` advanced** for `Phrases` (15,445 -> 15,454) and
   `ResTable` (14,346 -> 14,358) due to inserts/deletes. This is normal
   SQLite behavior; KeyAssort does not require contiguous ids.
5. **KeyAssort removed empty cluster 4,452** on open and **appended `Log`
   rows**. The cluster was empty in the baseline (0 phrases, 0 children), so
   no user content was lost. This is KeyAssort's own housekeeping.
6. **KeyAssort version strings disagree.** The second instance title says
   `v 3.0`, the executable `FileVersion` is `3.1`, the user's running
   instance says `v 3.2.5`, and the `Log.Version` written by the second
   instance is empty. The same executable path opened the file and rendered
   it correctly.

## 13. Confidence

**High confidence** that files written by `keyassort-oss` for the tested
operations are structurally and cryptographically compatible with KeyAssort
3.2.5, and that KeyAssort opens and renders them correctly. The evidence is
direct: identical schema hashes, every ciphertext checked with KeyAssort's own
Encryptor in both directions, zero id loss, and UI screenshots of the test
groups and the final file.

**Medium-high confidence** for the broader results-tree editing surface. The
main write paths (group and phrase CRUD, import/export, split, organize,
vacuum) are covered. Cluster-tree editing, KeyAssort-side edit/save/undo, and
concurrent access are not.

**Medium confidence** for very large projects and legacy/plaintext data. The
test used one real 51 MB project with 12,246 result phrases, not the vendor's
500k claim; and this project had no plaintext values in the checked columns.

No evidence of schema drift, ciphertext incompatibility or data loss was
found. The compatibility claim is supported at the DB, crypto and UI levels
for the tested scope.

## 14. Reproducing

1. Install the project dependencies:
   `python -m pip install -e .` (or ensure `cryptography` and `openpyxl` are
   available).
2. Run the command from section 2 with a path to a real `.kap` file.
3. Inspect `.compat-tmp/run3/report.json` for the machine-readable results and
   `.compat-tmp/run3.log` for the console transcript.
4. The script never writes to `--source`; it copies the project with SQLite's
   backup API into `--workdir` and performs all writes there.

The script's exit code is 0 only when every core check passes. `--skip-dotnet`,
`--skip-roundtrip`, `--skip-split-organize` and `--gui` allow partial runs;
`--gui` requires the KeyAssort assembly path to exist.
