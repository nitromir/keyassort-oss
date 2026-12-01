# Architecture and public API

This document is the contract between the core library, the CLI and the web UI.
Keep it in sync when the API changes.

## Package layout

```
src/keyassort/
  __init__.py
  crypto.py      # KeyAssort AES encrypt/decrypt
  db.py          # low-level SQLite helpers, schema introspection
  kap.py         # KapProject: high-level read/write API
  models.py      # dataclasses: Group, Phrase, Cluster, ProjectInfo
  importer.py    # CSV/XLSX import
  exporter.py    # CSV/XLSX export
  languages.py   # language detection, grouping and splitting
  validate.py    # integrity checks
  cli.py         # argparse CLI, entry point `ka`
  web/
    app.py       # FastAPI application factory
    templates/
    static/
```

## KapProject contract

```python
class KapProject:
    def __init__(self, path: str | Path, readonly: bool = False): ...
    def close(self) -> None: ...
    def __enter__(self) -> "KapProject": ...
    def __exit__(self, *exc) -> None: ...

    # read
    def info(self) -> ProjectInfo: ...
    def tree(self, tab: str = "results") -> list[Group]: ...
    def groups(self, parent_id: int | None = None, tab: str = "results") -> list[Group]: ...
    def group(self, group_id: int, tab: str = "results") -> Group: ...
    def phrases(self, group_id: int | None = None, search: str | None = None,
                limit: int = 500, offset: int = 0,
                tab: str = "results") -> list[Phrase]: ...
    def stats(self) -> dict: ...

    # write
    def create_group(self, name: str, parent_id: int = 0, tab: str = "results") -> int: ...
    def rename_group(self, group_id: int, name: str, tab: str = "results") -> None: ...
    def move_group(self, group_id: int, new_parent_id: int, tab: str = "results") -> None: ...
    def delete_group(self, group_id: int, recursive: bool = False,
                     tab: str = "results") -> None: ...
    def add_phrase(self, group_id: int, text: str, tab: str = "results") -> int: ...
    def delete_phrase(self, phrase_row_id: int, tab: str = "results") -> None: ...
    def move_phrase(self, phrase_row_id: int, new_group_id: int,
                    tab: str = "results") -> None: ...

    # bulk
    def export_csv(self, path, group_id: int | None = None, *, recursive: bool = True) -> int: ...
    def export_xlsx(self, path, group_id: int | None = None, *, recursive: bool = True) -> int: ...
    def import_csv(self, path, group_id: int, column: str | int = 0) -> int: ...
    def import_xlsx(self, path, group_id: int, column: str | int = 0) -> int: ...
    def split_mixed_languages(self, min_phrases: int = 5) -> dict: ...
    def organize_by_language(self) -> dict: ...
    def validate(self) -> dict: ...
    def vacuum(self) -> None: ...
```

`tab` is `"results"` for `ResTable` or `"clusters"` for `Clusters`.
Group ids are only unique within a tab: the same numeric id can exist in both
`Clusters` and `ResTable`, so every API call that takes a group id also takes a
`tab` (the web UI exposes it as `?tab=clusters`).

Model fields used by the UI: `Group.phrase_count`, `Group.children`,
`Phrase.row_id` (the `ResTable` row id) and `Phrase.phrase_id` (the master
`Phrases.Id`). Cluster-tab phrases are `Phrases` rows, so `row_id == phrase_id`
there; add/delete/move phrase operations apply to the results tab.

All write methods must run inside a transaction and must preserve the
invariants in `docs/kap-format.md`. `delete_group(recursive=False)` must refuse
to delete a non-empty group. Destructive operations create a
`<kap>.bak-<timestamp>` backup first.

## Web UI contract

The web app imports `KapProject` from `keyassort.kap` and uses the methods
above. It must not talk to SQLite directly. Routes:

```
GET  /                         overview + project stats
GET  /tree?tab=results         group tree
GET  /groups/{id}              group details + phrases
GET  /groups/{id}/phrases      paginated phrase table (HTMX)
POST /groups                   create group
POST /groups/{id}/rename
POST /groups/{id}/move
POST /groups/{id}/delete
POST /phrases                  add phrase
POST /phrases/{id}/delete
POST /phrases/{id}/move
GET  /export.csv?group_id=...
GET  /export.xlsx?group_id=...
GET  /search?q=...
```

The UI is single-project, local-only, no authentication in the MVP.

## Safety rules

- Never modify the source `.kap` in tests; copy it to a temporary directory.
- Every destructive operation creates a `.bak-<timestamp>` copy first unless
  the project is opened read-only.
- `validate()` must check `pragma integrity_check`, `pragma foreign_key_check`,
  dangling `parentID`, empty groups and phrase/group counts.
