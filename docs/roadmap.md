# Roadmap

## 0.1 — format-compatible toolkit (done)

- [x] Reverse-engineer the `.kap` schema and encryption
- [x] Read/write `KapProject` core
- [x] CLI: info, tree, groups, phrases, export, import, edit, validate, vacuum
- [x] Language grouping and mixed-group splitting
- [x] Local web UI
- [x] Tests against a real project copy

## 0.2 — keyword workflows (done)

- [x] CSV/XLSX column mapping presets
- [x] Frequency (`PhrasesWordstat`) import and display
- [x] URL/SERP table browsing (`SprUrls`, `UrlsAll`)
- [x] Duplicate and near-duplicate phrase detection
- [x] Bulk group operations (merge, clone, sort by frequency)

## 0.3 — clustering (done)

- [x] Offline token-overlap clustering
- [x] SERP-overlap clustering from imported SERP snapshots
- [x] Wordstat / search-engine loaders behind a plugin interface
- [x] Clustering quality metrics and comparison

## 0.4 — full parity (in progress)

- [x] Key Collector 4 import/export
- [x] Three-sheet Excel export
- [x] Position history import/report
- [x] Top thematic and top URLs per group/cluster
- [x] XMLRiver SERP/Wordstat/suggestion collection
- [x] Settings page and notifications
- [x] KeyAssort-like dual-pane workspace with lazy phrase loading, filters,
      drag-and-drop, group/phrase CRUD and the clustering dialog
- [ ] Remaining gaps in `docs/audit/WAVE1-STATUS.md`

## Later

- [ ] Multi-project workspace
- [ ] Packaging (PyInstaller / pipx)
- [ ] English UI alongside Russian
