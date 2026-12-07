# keyassort-oss

Open-source toolkit for **KeyAssort** `.kap` keyword-research projects.

KeyAssort is a Windows keyword clustering tool. Its project files are SQLite
databases with encrypted group and phrase names. This project provides a
compatible reader/writer, a CLI and a local web UI, built from the public
behaviour of the format and from reverse engineering of the original binaries.

Not affiliated with the KeyAssort authors. The format was reconstructed by
inspection; always keep backups of your `.kap` files.

## Status

The toolkit is tested against a real 48 MB `.kap` project (826 tests pass,
1 skipped). It covers the day-to-day operations on an existing `.kap` project:

- open a `.kap` project read-only or read/write;
- work in a KeyAssort-like dual-pane workspace: cluster and result trees,
  lazy phrase loading, filters, drag-and-drop moves, group/phrase CRUD,
  clustering dialog, engine switch and status bars;
- browse the cluster tree and the results tree;
- search phrases and groups;
- create/rename/move/delete groups and phrases;
- import/export keyword lists, SERP data, positions and Key Collector files;
- clean phrases (stop words, duplicates, find/replace, boolean filters);
- cluster by SERP overlap (soft/middle/hard, strength, migration, TOP-N,
  markers, exclusions, compare tops, expansion);
- analyse top thematic sites and top URLs per phrase/group/cluster;
- collect SERP, Wordstat and suggestions through XMLRiver;
- split mixed-language groups and organise groups by language;
- plan content pages, capture real references, register brief/map/draft/self-check
  artifacts, and export a private page pack;
- validate the database and vacuum it;
- run everything from a CLI or a local web UI.

Remaining gaps are tracked in
[docs/audit/WAVE1-STATUS.md](docs/audit/WAVE1-STATUS.md).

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
ka import project.kap keywords.txt
ka import project.kap --group 123 keywords.csv
ka serp-import project.kap serp.csv --engine google
ka cluster project.kap --mode middle --strength 3 --top-n 10 --engine google
ka niche-top project.kap --engine google --limit 20
ka niche-urls project.kap --cluster 4479 --engine google
ka stopwords project.kap --create "Мои стоп-слова"
ka duplicates project.kap --mode general
ka export-vendor project.kap -o report.xlsx
ka validate project.kap
ka vacuum project.kap
ka content pages project.kap --json
ka content artifacts project.kap --page PAGE_ID --task TASK_ID
ka content export project.kap --page PAGE_ID --task TASK_ID -o page-pack.zip --mode full
ka content exports project.kap --page PAGE_ID
ka content sources project.kap --task TASK_ID
ka content source project.kap SOURCE_VERSION_ID --limit 4000
ka content tasks project.kap --page PAGE_ID
ka content task project.kap TASK_ID
ka web project.kap --port 8765
ka-content-mcp project.kap
```

The content commands never write the `.kap` database. They use only the
`<project.kap>.content/` sidecar; `content export` writes its ZIP to the chosen
destination. `content export` accepts registered snapshots, artifacts and
immutable source versions; `metadata` mode omits retained bodies. The Jina
reader is the production default and is enabled only when `JINA_API_KEY` is
present. The deterministic fake reader is test-only and is exposed only when
`KEYASSORT_CONTENT_FAKE=1`. HTTP routes, the web UI, CLI and the MCP stdio
server all use the same services.

`ka-content-mcp` is scoped to one `.kap` file and exposes bounded reads plus
private export. Task start/stop and KAP writes are not exposed through MCP;
those remain HTTP/UI operations. The server speaks JSON-RPC over stdio, one
JSON object per line, and never prints logs to stdout.

## Web UI

```bash
ka web project.kap
```

Then open http://127.0.0.1:8765 .

The UI is local-only by default and never uploads anything. Content write
routes additionally require a trusted Host and either a same-origin browser
write session (CSRF double-submit) or an explicit `KEYASSORT_CONTENT_WRITE_TOKEN`
bound to `KEYASSORT_CONTENT_WRITE_PROJECT`; see [docs/web-ui.md](docs/web-ui.md).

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
- [docs/audit/WAVE1-STATUS.md](docs/audit/WAVE1-STATUS.md) — implemented modules and remaining gaps

## License

MIT. See [LICENSE](LICENSE).
