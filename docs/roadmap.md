# Roadmap

## 0.1 — format-compatible toolkit (current)

- [x] Reverse-engineer the `.kap` schema and encryption
- [ ] Read/write `KapProject` core
- [ ] CLI: info, tree, groups, phrases, export, import, edit, validate, vacuum
- [ ] Language grouping and mixed-group splitting
- [ ] Local web UI
- [ ] Tests against a real project copy

## 0.2 — keyword workflows

- [ ] CSV/XLSX column mapping presets
- [ ] Frequency (`PhrasesWordstat`) import and display
- [ ] URL/SERP table browsing (`SprUrls`, `UrlsAll`)
- [ ] Duplicate and near-duplicate phrase detection
- [ ] Bulk group operations (merge, clone, sort by frequency)

## 0.3 — clustering

- [ ] Offline token-overlap clustering
- [ ] SERP-overlap clustering from imported SERP snapshots
- [ ] Wordstat / search-engine loaders behind a plugin interface
- [ ] Clustering quality metrics and comparison

## Later

- [ ] Import/export of KeyAssort-native formats beyond CSV/XLSX
- [ ] Multi-project workspace
- [ ] Packaging (PyInstaller / pipx)
- [ ] English UI alongside Russian
