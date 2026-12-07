# Web UI

Local, single-project, server-rendered interface for a `.kap` project. It is
built on the public `KapProject` API only and never touches SQLite directly.

## Run

```bash
ka web path/to/project.kap
# equivalent:
python -m keyassort.web.app path/to/project.kap
```

Open <http://127.0.0.1:8765>. Options:

```bash
ka web project.kap --port 8766 --readonly
python -m keyassort.web.app project.kap --port 8766 --readonly
```

`--readonly` opens the project without write access: all forms disappear and
every `POST` answers `403`. The server binds to `127.0.0.1` by default, serves
no external assets and works fully offline.

## Content write policy

Content writes have their own authorization boundary; `--readonly` alone is not
the whole policy. Every mutating `/api/content/*` route checks, before any
service call:

- a trusted `Host` (loopback names by default; `--host` and
  `KEYASSORT_WEB_TRUSTED_HOSTS` add deployment names);
- a same-origin `Origin` and the `ka_write_token` double-submit cookie echoed in
  `X-KeyAssort-CSRF` for the browser UI (the frontend `api()` helper does this);
- alternatively, an external agent sends `Authorization: Bearer …` or
  `X-KeyAssort-Write-Token` matching `KEYASSORT_CONTENT_WRITE_TOKEN`, and the
  open project must equal `KEYASSORT_CONTENT_WRITE_PROJECT` (defaults to the
  project given to `create_app`).

The token is read from the environment only. It is never stored in the `.kap`,
sidecar, task events, exports or logs. Switching to another project does not
transfer an external token to that project.

## What the UI does

| Page | Route | Notes |
| --- | --- | --- |
| Overview | `GET /` | project path, group/phrase counts, integrity report, exports |
| Tree | `GET /tree?tab=results\|clusters` | both tabs, nested groups, create group |
| Group | `GET /groups/{id}` | name, parent, phrase count, subgroups, phrase table |
| Phrase table | `GET /groups/{id}/phrases` | pagination (`page`, `limit`), in-group search (`search`) |
| Global search | `GET /search?q=` | matches group names and phrase texts |
| Export | `GET /export.csv`, `GET /export.xlsx` | optional `group_id` |

Write operations are `POST` + redirect (`303`): `POST /groups`,
`POST /groups/{id}/rename`, `POST /groups/{id}/move`,
`POST /groups/{id}/delete`, `POST /phrases`, `POST /phrases/{id}/delete`,
`POST /phrases/{id}/move`. The result is reported through a flash message
(success or error) on the following page.

Destructive forms ask for confirmation in the browser. `delete_group` without
the "recursive" checkbox refuses to remove a non-empty group — the error is
shown as a flash message and nothing is deleted.

## Behaviour details

- Every page is rendered on the server with Jinja2; the only JavaScript is a
  small local file that adds confirmation dialogs and refreshes the phrase
  table in place. Without JavaScript the same URLs return full pages.
- Pagination and search links return a full page unless the request is a
  fragment request (`X-Requested-With: fetch`, `HX-Request: true` or
  `?fragment=1`), in which case the phrase-table fragment is returned.
- Core errors are converted into an error page or a flash message with the
  original text, never an unhandled `500`.
- Exports are written to a temporary file and streamed; the file is deleted
  after the response.

## Tests

```bash
PYTHONPATH=src python -m pytest tests/test_web.py -q
```

The tests copy a real `.kap` project to a temporary directory and never modify
the source. Set `KEYASSORT_TEST_KAP=/path/to/project.kap` to choose the sample;
otherwise `examples/bozzone.kap`, `docs/keyword-research/bozzone.kap` and
`../vikna-apk/docs/keyword-research/bozzone.kap` are probed.
