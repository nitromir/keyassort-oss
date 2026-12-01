# keyassort-oss

Open-source toolkit for **KeyAssort** `.kap` keyword-research projects.

KeyAssort is a Windows keyword clustering tool. Its project files are SQLite
databases with encrypted group and phrase names. This project provides a
compatible reader/writer, a CLI and a local web UI, built from the public
behaviour of the format and from reverse engineering of the original binaries.

Not affiliated with the KeyAssort authors. The format was reconstructed by
inspection; always keep backups of your `.kap` files.

## Status

MVP works and is tested against a real 48 MB `.kap` project (132 tests pass).
It covers the day-to-day operations on an existing `.kap` project:

- open a `.kap` project read-only or read/write;
- browse the cluster tree and the results tree;
- search phrases and groups;
- create/rename/move/delete groups and phrases;
- import keyword lists from CSV/XLSX;
- export groups and phrases to CSV/XLSX;
- split mixed-language groups and organise groups by language;
- validate the database and vacuum it;
- run everything from a CLI or a local web UI.

Not implemented yet: SERP-overlap clustering and Wordstat loading. The format
layer, editing and language tools are complete; clustering is the next
milestone (see [docs/roadmap.md](docs/roadmap.md)).

## Install

```bash
python -m pip install -e .
```

Python 3.10+ is required.

## CLI

```bash
ka info project.kap
ka tree project.kap
ka groups project.kap --language ru
ka phrases project.kap --group 123 --search "crm"
ka export project.kap --group 123 --format xlsx -o group.xlsx
ka import project.kap --group 123 keywords.csv
ka validate project.kap
ka vacuum project.kap
ka web project.kap --port 8765
```

## Web UI

```bash
ka web project.kap
```

Then open http://127.0.0.1:8765 .

The UI is local-only by default and never uploads anything.

## Format compatibility

The `.kap` format is a SQLite 3 database. Group names and phrase text are
encrypted with AES-128-CBC, PKCS#7, a fixed key and IV recovered from
`KeyAssort.Security.Encryptor`. See [docs/kap-format.md](docs/kap-format.md)
for the full table map and invariants.

## Documentation

- [docs/kap-format.md](docs/kap-format.md) — database schema and invariants
- [docs/dotnet-api.md](docs/dotnet-api.md) — .NET assembly map
- [docs/native-core.md](docs/native-core.md) — Ghidra analysis of the native core
- [docs/roadmap.md](docs/roadmap.md) — planned work

## License

MIT. See [LICENSE](LICENSE).
