"""Oracle-derived parity tests for positions and niche analysis.

Fixtures:

* ``real_kap_path`` — a temporary copy of the reference project
  ``vikna-apk/docs/keyword-research/bozzone.kap`` (skipped when absent);
* ``tests/fixtures/golden/top-4479.xlsx`` — the vendor export
  ``ТОП по группе`` for cluster 4479, captured from KeyAssort 3.2.5.

The expected top-thematic list is transcribed from
``docs/audit/screenshots/20-top-topics.png`` (Google tab).  The vendor groups
by ``scheme://host``, so ``https://sourceforge.net`` is 2,062 / 1,393 while the
single ``http://sourceforge.net`` row is a separate group below the threshold.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from keyassort import KapError
from keyassort.formats import export_top_urls
from keyassort.kap import KapProject
from keyassort.niche import NicheAnalysis
from keyassort.positions import PositionColumn, PositionStore

FIXTURES = Path(__file__).resolve().parent / "fixtures"
TOP_4479 = FIXTURES / "golden" / "top-4479.xlsx"

#: ``docs/audit/screenshots/20-top-topics.png``, Google tab, rows 1-20.
ORACLE_TOP_THEMATIC = [
    ("https://play.google.com", 7272, 2765),
    ("https://www.youtube.com", 6197, 4518),
    ("https://www.reddit.com", 3998, 3277),
    ("https://apps.apple.com", 2944, 1122),
    ("https://www.getapp.com", 2693, 1657),
    ("https://sourceforge.net", 2062, 1393),
    ("https://www.salesforce.com", 1904, 1742),
    ("https://slashdot.org", 1878, 1237),
    ("https://www.facebook.com", 1635, 1290),
    ("https://apps.microsoft.com", 1422, 706),
    ("https://gitnux.org", 1354, 907),
    ("https://www.cloudcc.com", 1318, 736),
    ("https://www.zoho.com", 1297, 1260),
    ("https://www.capterra.com", 1144, 1014),
    ("https://www.linkedin.com", 1069, 902),
    ("https://www.g2.com", 1060, 938),
    ("https://www.microsoft.com", 995, 730),
    ("https://www.amocrm.ru", 927, 269),
    ("https://www.softwareworld.co", 903, 746),
    ("https://zapier.com", 900, 893),
]


def _phrase_id(project: KapProject, text: str) -> int:
    for phrase in project.phrases(limit=0):
        if phrase.text == text:
            return phrase.phrase_id
    raise AssertionError(f"phrase not found: {text}")


def _oracle_group_rows() -> list[tuple[object, ...]]:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.load_workbook(TOP_4479, data_only=True)
    try:
        sheet = workbook["ТОП по группе"]
        return [tuple(row) for row in sheet.iter_rows(min_row=2, values_only=True)]
    finally:
        workbook.close()


def _insert_serp_rows(
    project: KapProject, rows: list[tuple[int, int, str, int]]
) -> None:
    """Insert ``(phrase_id, position, url, engine)`` SERP rows."""
    conn = project.connection
    for phrase_id, position, url, engine in rows:
        parsed = url.split("://", 1)
        scheme = parsed[0]
        host = parsed[1].split("/", 1)[0]
        cursor = conn.execute(
            "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, '', ?)",
            (url, host, scheme),
        )
        conn.execute(
            "INSERT INTO SprUrls (id_phrase, npp, id_url, SearchSystem) "
            "VALUES (?, ?, ?, ?)",
            (phrase_id, position, int(cursor.lastrowid), engine),
        )


def test_top_thematic_matches_oracle_top20(real_kap_path: Path) -> None:
    with KapProject(real_kap_path, readonly=True) as project:
        niche = NicheAnalysis(project)
        assert (
            niche.top_thematic(min_occurrences=10, limit=20, engine="google")
            == ORACLE_TOP_THEMATIC
        )
        # The Yandex tab is empty in the reference project.
        assert niche.top_thematic(min_occurrences=10, limit=0, engine="yandex") == []
        # http and https are separate groups; the http sourceforge row is alone.
        sites = {
            origin: (mentions, phrases)
            for origin, mentions, phrases in niche.top_thematic(
                min_occurrences=1, limit=0, engine="google"
            )
        }
        assert sites["https://sourceforge.net"] == (2062, 1393)
        assert sites["http://sourceforge.net"] == (1, 1)


def test_top_thematic_splits_scheme_and_host(project: KapProject) -> None:
    phrase_id = _phrase_id(project, "crm for agency")
    _insert_serp_rows(
        project,
        [
            (phrase_id, 1, "https://split.example/page", 2),
            (phrase_id, 2, "http://split.example/page", 2),
        ],
    )
    assert NicheAnalysis(project).top_thematic(
        min_occurrences=1, engine="google"
    ) == [
        ("http://split.example", 1, 1),
        ("https://split.example", 1, 1),
    ]


def test_group_top_4479_matches_oracle_export(real_kap_path: Path) -> None:
    oracle = _oracle_group_rows()
    assert len(oracle) == 90
    with KapProject(real_kap_path, readonly=True) as project:
        result = NicheAnalysis(project).top_urls_with_phrases(
            cluster_id=4479, engine="google", top_n=10
        )
    ours = [
        (item["url"], item["count"], phrase["text"], phrase["position"])
        for item in result
        for phrase in item["phrases"]
    ]
    assert ours == oracle


def test_export_top_4479_matches_oracle_export(
    real_kap_path: Path, tmp_path: Path
) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    oracle = _oracle_group_rows()
    target = tmp_path / "top-4479.xlsx"
    with KapProject(real_kap_path, readonly=True) as project:
        assert export_top_urls(project, target, cluster_id=4479, top_n=10) == len(oracle)
    workbook = openpyxl.load_workbook(target, data_only=True)
    try:
        sheet = workbook["ТОП по группе"]
        rows = [tuple(row) for row in sheet.iter_rows(min_row=2, values_only=True)]
    finally:
        workbook.close()
    assert rows == oracle


def test_prune_history_cutoff(project: KapProject) -> None:
    store = PositionStore(project)
    store.add_column(PositionColumn(name="Y"))
    phrase_id = _phrase_id(project, "crm for agency")
    conn = project.connection
    for point_date, value in (
        ("2024-01-01", 5),
        ("2024-02-01", 3),
        ("2024-03-01", 1),
    ):
        conn.execute(
            "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems) "
            "VALUES (?, 'Y', ?, ?, 1)",
            (phrase_id, point_date, value),
        )

    assert store.prune_history("15.02.2024") == 2
    assert [point.date for point in store.history(phrase_id, "Y")] == ["2024-03-01"]
    assert store.prune_history("2024-02-15") == 0
    with pytest.raises(KapError):
        store.prune_history("not a date")


def test_prune_history_rejects_readonly(readonly_project: KapProject) -> None:
    with pytest.raises(KapError):
        PositionStore(readonly_project).prune_history("2024-01-01")
