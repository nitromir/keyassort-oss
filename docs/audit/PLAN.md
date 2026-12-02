# Audit plan: completeness, compatibility and stack fit

Status: explore/audit only. No feature implementation in this pass.

## The questions

1. Which features does KeyAssort actually have (website + running Windows app)?
2. Which of them did keyassort-oss implement, partially implement, or miss?
3. How do we prove the `.kap` files we write still open and behave correctly in
   the original KeyAssort?
4. Is Python + SQLite + FastAPI an adequate stack for the real data sizes
   (500k phrases claimed by the vendor), and where does it stop scaling?
5. Should the project be a format-compatible reimplementation (current path),
   a full IL port, or a hybrid/wrapper?

## Evidence sources

- https://keyassort.com/ (overview, manual, instructions, fast-start, history,
  FAQ, download)
- Running KeyAssort 3.2.5 (PID visible in the session) and its UI
- `docs/dotnet-api.md`, `docs/dotnet-types.json` (488 real types, 8,199 total)
- `docs/kap-format.md`, `docs/schema.sql`
- The current `src/keyassort` implementation and tests
- A temp copy of `bozzone.kap` (51 MB, 12,246 result phrases, 278,000 SERP
  rows, 132,301 URLs)

## Deliverables

| File | Owner | Content |
| --- | --- | --- |
| `website-features.md` | A | every feature/workflow claimed on the site |
| `feature-matrix.md` / `.json` | B | .NET type/method -> feature -> implementation status |
| `keyassort-ui-map.md` | C | menus, tabs, dialogs, workflows observed in the app |
| `stack-fit.md` | D | benchmarks and scaling limits of the current stack |
| `compatibility.md` | E | round-trip and open-in-KeyAssort evidence |
| `approach.md` | F | format-compatible vs full port vs hybrid, recommendation |

## Feature matrix schema

```
feature_id, feature, source, keyassort_types, keyassort_ui, oss_status,
oss_symbols, evidence, gap, priority
```

`oss_status` is one of: implemented, partial, missing, not-applicable.

## Compatibility evidence required

- Open a file written by keyassort-oss in KeyAssort 3.2.5 (screenshot + title).
- `pragma integrity_check`, `foreign_key_check`, dangling-parent checks.
- Decrypt names with KeyAssort's own `Security.Encryptor`.
- Compare counts and per-language totals before/after.
- Round-trip: export -> import -> export, compare row sets.
- At least one write operation per entity: group create/rename/move/delete,
  phrase add/move/delete, import/export, validate/vacuum.

## Big-data benchmark matrix

| Dataset | Phrases | URLs | Operation | Time | Memory |
| --- | ---: | ---: | --- | ---: | ---: |
| bozzone.kap | 13,889 | 132,301 | info/tree/search/validate/export | measured | measured |
| synthetic 100k | 100,000 | - | import/search/validate | measured | measured |
| synthetic 500k | 500,000 | - | import/search/validate | measured | measured |

The vendor claims 500k queries tested and 100k clustered in "a couple of
minutes". Clustering is a separate engine; the benchmark must say which
operations are comparable and which are not.
