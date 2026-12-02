# Collection behavior protocol (COL-01 .. COL-18)

Status: **implemented and fixture-verified against the documented XMLRiver
protocol; not yet diffed against a live oracle collection**. Owner: collection
agent. Oracle: KeyAssort 3.2.5 `Настройки программы → Сбор данных`, collection
toolbar, XMLRiver account. Ours: `src/keyassort/collect.py`.

Evidence classes used below:

- **verified** — the request/response shape is copied from the current XMLRiver
  API documentation (fetched 2026-12-02) and reproduced by a recorded fixture.
- **inferred** — the vendor does not publish it; the mapping from a KeyAssort
  setting to a provider parameter is reconstructed from the manual, the
  settings screenshot (`docs/audit/screenshots/11-settings-collect.png`), the
  `DataCollectionSettings`/`WSWordsParams` fields in `docs/dotnet-types.json`
  and the `Properties` keys of the reference project. No live request was made.

## Oracle settings observed

Screenshot 11 (`Настройки программы → Сбор данных`) and the manual
(`docs/audit/sources/website/instructions.md` §Сбор данных):

- Provider radio `XMLRiver.com`; `URL для запросов` is
  `https://xmlriver.com/search/xml?user=228&key=…` (the account URL already
  contains `user`/`key`).
- `Использовать прокси: Без прокси`, `Собирать: TOP 20`,
  `Домен www.google.com` + `.com`, `ID региона`, `Регион`,
  `Устройство: desktop`.
- The TOP 20 tooltip says: «При выборе TOP 20 по каждой фразе будет сделано
  2 запроса к сервису XMLRiver.» This is the paging rule: XMLRiver returns 10
  documents per request, so TOP N costs `ceil(N/10)` requests.
- Tabs `Google`, `Yandex`, `Wordstat`.
- Wordstat: `Парсить страниц`, `Парсить с частотами`, `Глубина парсинга`
  (depth 0 = 40 pages × 50 phrases; depth 1 = refinements first, then 40 pages
  for each refinement), `Область сбора` (left/right Wordstat column).
- Suggestions: target tab, region, browser language, `Перебор с пробелом в
  конце`, `Кириллица`.
- Stop words can be applied to collection.
- Status bar: `Баланс XMLRiver: 167.75р.` (COL-13).

`Properties` keys in the reference project (`bozzone.kap`) that belong to the
collector: `CntTOP=20`, `GoogleXMLDomen=.com`, `GoogleXMLCountry=0`,
`GoogleXMLLang=-`, `GoogleXMLUULE=0`, `ydxRegion=-1`, `ydxRegionRiver=-1`,
`WRegionRiver=''`, `WDevice=all`. These names are reproduced by
`CollectionSettings`; the account URL itself is not stored in the project.

## Verified provider protocol

All endpoints are `GET` unless stated. `user`/`key` come from the account URL
and are never duplicated. A query must not contain `&` (send `%26`).

### Google / Yandex SERP

| item | Google | Yandex |
| --- | --- | --- |
| endpoint | `/search/xml` | `/search_yandex/xml` |
| `page` | first page `1` | first page `0` |
| `groupby` | ignored since 2025-09, always 10 | `10` (TOP100 only with account setting) |
| region | `loc` (location id) | `lr` (Yandex region id) |
| language | `lr` (language code) | `lang` |
| country | `country` (id) | — |
| domain | `domain` (Google domain id) | `domain` (`ru`, `com`, `com.tr`, …) |
| device | `desktop`/`tablet`/`mobile` | `desktop`/`tablet`/`mobile` |

Response envelope (both engines):

```xml
<yandexsearch version="1.0"><response date="…">
  <results><grouping><page first="1" last="10">1</page>
    <group><doccount>1</doccount><doc>
      <url>https://…</url><title>…</title>
      <sitelinks><sitelink><url>https://…</url></sitelink></sitelinks>
    </doc></group>
  </grouping></results>
</response></yandexsearch>
```

The position is the `<doc>` order. A `<url>` nested under `<sitelink>` is not a
position and must not shift the ranking. Errors use
`<error code="N">message</error>`: code 15 means “no results” and is not a
failure; 31/42/45/103–107 are fatal; 110/111/115/201/202/203/500 are retryable.
A `<captcha>` element raises `CollectError`.

### Yandex Search API delayed mode (COL-15)

`/yandex/xml` with `delayed=1` returns `{"id": "…"}`. Poll
`/yandex/xml?req_id=…` no more often than every 10 seconds. The answer is
`{"done": true, "response": {"rawData": "<base64 XML>"}}`; error 203 means
“poll later”, 202 “not processed yet”, 121/204 “unknown id”.

### Wordstat (COL-01/02/03/17)

`/wordstat/json` with `query`, `page` (first page `1`), `pagetype=words`,
`regions` (Yandex region id), `device` (`all`/`desktop`/`phone`/`tablet`).
Response:

```json
{"content": {
  "hasNextPage": "yes", "currentPage": "1", "regions": "213",
  "includingPhrases": {"items": [{"number": "12 345", "phrase": "…"}]},
  "phrasesAssociations": {"items": [{"number": "7 777", "phrase": "…"}]}
}}
```

`includingPhrases` is the left Wordstat column, `phrasesAssociations` the right
one; `Область сбора` selects which list is stored. `hasNextPage` ends paging.
Numbers arrive with spaces/non-breaking spaces and are parsed as integers.
The legacy XML shape (`<wordstat><words><word count="N">phrase</word>`) is still
accepted.

Frequency kinds (manual «Частоты WS»): base = plain query, phrase (фразовая) =
`"phrase"`, exact (точная) = `!"phrase"`, refined (уточнённая) = the frequency
of a refinement collected with depth > 0. `DEFAULT_FREQUENCY_COLUMNS` maps them
to `P_N1..P_N4`; the UI asks the user for this mapping and `ColumnsSettings.WSType`
is the vendor's marker for it (empty in the reference project, so the default
mapping is **inferred**).

Depth: 0 collects `pages` pages for each seed; 1 first collects the
refinements of the seed, then `pages` pages for every refinement (the manual's
40 × 50 example). The frequency filter (`FrequencyMin`/`FrequencyMax`) drops
refinements outside the range; explicitly requested seeds are kept. Stop words
drop matching refinements. Both filters are **inferred** from the manual; the
exact matching mode (substring vs word form) is not observable offline.

### Suggestions (COL-04)

`POST` to the search endpoint with `setab=tips`, JSON body
`{"phrases": ["…"]}` (1–50 phrases per request, billed per phrase), and
`loc`/`country`/`lr` for Google or `domain`/`lr` for Yandex. Response:
`{"phrases": ["…"]}`. The brute-force options generate queries from the
alphabets: Cyrillic `абвгдеёжзийклмнопрстуфхцчшщъыьэюя`, Latin, digits;
`Перебор с пробелом в конце` inserts a space between the seed and the letter,
`в начале` prepends it. `cyrillic_only` keeps only Cyrillic suggestions.

### Similar questions (COL-05)

`setab=rq&count=N` (N ≤ 50) on the search endpoint. Response blocks:

```xml
<relatedQuestions><item><question>…</question><title>…</title></item></relatedQuestions>
<relatedQuestions><question><title>…</title></question></relatedQuestions>
<relatedSearches><query><title>…</title></query></relatedSearches>
```

Google `Другие также ищут` is the `relatedQuestions` block; Yandex `Люди ищут`
is parsed from `relatedQuestions` and, as a fallback, `relatedSearches`
(**inferred** for Yandex: XMLRiver documents the block for the shared envelope
but not per engine).

### Balance (COL-13)

`/api/get_balance/?user=…&key=…` returns a plain number (for example
`167.75`). `Collection.balance()` parses it; a non-numeric answer raises.

## Database effects and write policy

`CollectionWriter` writes one phrase per transaction; an interrupted run keeps
the previous rows of phrases it did not reach.

| Table | Write |
| --- | --- |
| `SprUrls` | replaced per `(phrase, SearchSystem)` by `SerpRepository.set_phrase_urls`; `npp` is the position |
| `UrlsAll` | inserted/reused by URL; never deleted for unrelated rows |
| `ParValueImp` | `P_N1..P_N10` + `P_NxDate` for the mapped frequency kinds |
| `PhrasesWordstat` | `(seed, seed)` root plus `(refinement, seed)` edges; stale edges of that seed are removed |
| `Properties` | the nine collector keys above, `INSERT … ON CONFLICT DO UPDATE`; other keys untouched |
| `ListUrls` | never modified; the SERP garbage collector preserves pinned URLs |

`SearchSystem` is `1 = Yandex`, `2 = Google` (`serp.ENGINE_IDS`). New phrases
created by a collection are `Visible = 1`, `Cluster = -1`.

## Implementation map

| ID | Behavior | Status |
| --- | --- | --- |
| COL-01 | Wordstat phrase collection | implemented: `collect_wordstat` (left/right column, pages) |
| COL-02 | Wordstat frequency collection | implemented: `collect_wordstat_frequencies`, `CollectionWriter.write_frequencies` |
| COL-03 | paging, depth, frequency filter | implemented: `pages`, `depth`, `freq_min`/`freq_max` |
| COL-04 | Google/Yandex suggestions | implemented: POST JSON, brute-force alphabets, Cyrillic filter |
| COL-05 | similar questions | implemented: `collect_questions` (Google verified, Yandex inferred) |
| COL-06 | Google SERP | implemented: paging, `loc`/`country`/`lr`/`domain`/`device`, TOP N |
| COL-07 | Yandex SERP | implemented: paging, `lr`/`lang`/`domain`/`device`, TOP N |
| COL-08 | source constraint | implemented: Google and Yandex only through XMLRiver |
| COL-09 | both engines in one project | implemented: `SearchSystem` 1/2, independent rows |
| COL-10 | resume/cancel/clear | partial: `skip`, `stop()`, `reset()`, `SerpRepository.clear`; no UI resume prompt |
| COL-11 | re-collect selected phrases | implemented: per-phrase replace |
| COL-12 | geo-dependence | not computed; `GeoMatches*` columns preserved by `kap.py` |
| COL-13 | balance | implemented: `balance()` |
| COL-14 | concurrent collections | implemented: `threads=` on SERP/Wordstat, per-service in the vendor |
| COL-15 | delayed Yandex | implemented: submit/poll/base64, 203 retry |
| COL-16 | captcha | partial: `<captcha>` raises a retryable `CollectError`; no anti-captcha service |
| COL-17 | Wordstat grouping | implemented: `PhrasesWordstat` edges via `write_wordstat_edges` |
| COL-18 | SEO-service import | unchanged: generic CSV/XLSX import (`importer.py`) |

## Fixtures and tests

`tests/fixtures/collect/` contains the recorded provider responses:
`serp_google_page1/2.xml`, `serp_yandex_page0.xml`, `serp_error_15/42.xml`,
`wordstat_page1/2.json`, `wordstat_legacy.xml`, `suggest_google/yandex.json`,
`questions_google/yandex.xml`, `balance.txt`, `yandex_delayed_*.json`.

`tests/test_collect_parity.py` covers paging, position/sitelink handling,
error codes, delayed mode, Wordstat columns/depth/filter/stop words, frequency
kinds, suggestions POST and brute force, questions, balance and the project
writes. `tests/test_collect.py` keeps the original transport-injection tests.
No test uses the network.

## Divergences and open questions

1. **No live oracle diff yet.** The fixtures encode the documented XMLRiver
   protocol, not a KeyAssort request captured on the wire. A proxy capture of
   one `Кластеризовать`/`Собрать` run would upgrade these to `verified`.
2. **Wordstat frequency-to-column mapping.** The vendor asks the user; the
   default `P_N1..P_N4` mapping is inferred. `ColumnsSettings.WSType` is empty
   in the reference project, so the stored marker could not be confirmed.
3. **Stop-word matching mode during collection** is inferred as a
   case-insensitive substring; the cleaning module has richer word-form modes.
4. **Yandex similar questions** use `relatedQuestions` first and
   `relatedSearches` as fallback; the vendor may use only one of them.
5. **Threads**: the vendor stores per-service limits (`AllowThreadsRiver`,
   `cntGoogleXMLThreads`, `cntYdxRiverThreads`); ours exposes one `threads`
   argument per call and defaults to sequential.
6. **Resume prompt** (COL-10) is a UI behavior; the collector supports `skip`
   but does not decide when to prompt.
