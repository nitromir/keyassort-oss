"""T-08 backend: импорт «С данными о поисковой выдаче» (phrase + URL)."""

from __future__ import annotations

import openpyxl

from keyassort.crypto import encrypt
from keyassort.serp import import_serp_urls, inspect_serp_file, read_serp_rows


def _write_csv(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def _phrase_row(project, text):
    return project.connection.execute(
        "SELECT Id, Cluster, Visible, idTab FROM Phrases WHERE Phrase = ?",
        (encrypt(text),),
    ).fetchone()


def _serp_rows(project, phrase_id, engine):
    return project.connection.execute(
        "SELECT s.npp, u.url FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
        "WHERE s.id_phrase = ? AND s.SearchSystem = ? ORDER BY s.npp",
        (phrase_id, engine),
    ).fetchall()


def test_read_and_inspect_wide_csv(tmp_path, project):
    source = _write_csv(
        tmp_path / "serp.csv",
        "Фраза;URL1;URL2;URL3\n"
        "купить слона;https://a.example/1;https://b.example/2;\n"
        "слон цена;https://a.example/3;;\n",
    )
    info = inspect_serp_file(source)
    assert info["suggested_phrase_column"] == 0
    assert info["url_columns"] == [1, 2, 3]
    assert info["rows"] == 2
    rows = read_serp_rows(source, phrase_column="Фраза")
    assert rows[0] == {
        "phrase": "купить слона",
        "urls": ["https://a.example/1", "https://b.example/2"],
    }


def test_import_serp_creates_phrases_and_sprurls(tmp_path, project):
    source = _write_csv(
        tmp_path / "serp.csv",
        "Ключевое слово;URL1;URL2\n"
        "купить слона;https://a.example/1;https://b.example/2\n",
    )
    summary = import_serp_urls(
        project, source, phrase_column=0, engine="google"
    )
    assert summary["phrases_added"] == 1
    assert summary["serp_rows"] == 2
    assert summary["invalid_urls"] == 0

    phrase = _phrase_row(project, "купить слона")
    assert phrase is not None
    assert int(phrase["Cluster"]) == 0
    assert int(phrase["Visible"]) == 1
    assert int(phrase["idTab"]) == 1
    assert project.connection.execute(
        "SELECT count(*) FROM ParValueImp WHERE ID = ?", (phrase["Id"],)
    ).fetchone()[0] == 1
    rows = _serp_rows(project, int(phrase["Id"]), 2)
    assert [int(row["npp"]) for row in rows] == [1, 2]
    assert [row["url"] for row in rows] == [
        "https://a.example/1",
        "https://b.example/2",
    ]
    host = project.connection.execute(
        "SELECT host, LocalPath, Protocol FROM UrlsAll WHERE url = 'https://a.example/1'"
    ).fetchone()
    assert tuple(host) == ("a.example", "/1", "https")


def test_import_serp_repeat_without_replace_skips_and_replace_updates(tmp_path, project):
    source = _write_csv(
        tmp_path / "serp.csv", "Фраза;URL\nкупить слона;https://a.example/1\n"
    )
    import_serp_urls(project, source, phrase_column=0, url_column=1, engine="google")
    phrase = _phrase_row(project, "купить слона")
    again = import_serp_urls(project, source, phrase_column=0, url_column=1, engine="google")
    assert again["serp_rows"] == 0
    assert again["skipped_rows"] == 1
    assert len(_serp_rows(project, int(phrase["Id"]), 2)) == 1

    source2 = _write_csv(
        tmp_path / "serp2.csv", "Фраза;URL\nкупить слона;https://c.example/2\n"
    )
    replaced = import_serp_urls(
        project, source2, phrase_column=0, url_column=1, engine="google", replace=True
    )
    assert replaced["replaced_rows"] == 1
    assert [row["url"] for row in _serp_rows(project, int(phrase["Id"]), 2)] == [
        "https://c.example/2"
    ]


def test_import_serp_two_engines_do_not_touch_each_other(tmp_path, project):
    source = _write_csv(
        tmp_path / "serp.csv", "Фраза;URL1\nкупить слона;https://a.example/1\n"
    )
    import_serp_urls(project, source, phrase_column=0, engine="yandex")
    import_serp_urls(project, source, phrase_column=0, engine="google")
    phrase = _phrase_row(project, "купить слона")
    assert len(_serp_rows(project, int(phrase["Id"]), 1)) == 1
    assert len(_serp_rows(project, int(phrase["Id"]), 2)) == 1

    source2 = _write_csv(
        tmp_path / "serp2.csv", "Фраза;URL1\nкупить слона;https://c.example/3\n"
    )
    import_serp_urls(
        project, source2, phrase_column=0, engine="yandex", replace=True
    )
    assert [row["url"] for row in _serp_rows(project, int(phrase["Id"]), 1)] == [
        "https://c.example/3"
    ]
    assert [row["url"] for row in _serp_rows(project, int(phrase["Id"]), 2)] == [
        "https://a.example/1"
    ]


def test_import_serp_invalid_urls_and_xlsx(tmp_path, project):
    source = tmp_path / "serp.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["Фраза", "URL1", "URL2"])
    sheet.append(["купить слона", "not a url", "https://ok.example/"])
    workbook.save(source)
    summary = import_serp_urls(project, source, phrase_column=0, engine="google")
    assert summary["invalid_urls"] == 1
    assert summary["serp_rows"] == 1
    phrase = _phrase_row(project, "купить слона")
    rows = _serp_rows(project, int(phrase["Id"]), 2)
    assert [row["url"] for row in rows] == ["https://ok.example/"]


def test_import_serp_collapses_hosts(tmp_path, project):
    source = _write_csv(
        tmp_path / "serp.csv",
        "Фраза;URL1;URL2;URL3\n"
        "купить слона;https://a.example/1;https://a.example/2;https://b.example/3\n",
    )
    summary = import_serp_urls(project, source, phrase_column=0, engine="google")
    assert summary["serp_rows"] == 2
    phrase = _phrase_row(project, "купить слона")
    rows = _serp_rows(project, int(phrase["Id"]), 2)
    assert [row["url"] for row in rows] == [
        "https://a.example/1",
        "https://b.example/3",
    ]
    assert [int(row["npp"]) for row in rows] == [1, 2]


def test_import_serp_unknown_engine_raises(tmp_path, project):
    import pytest

    from keyassort.serp import SerpError

    source = _write_csv(
        tmp_path / "serp.csv", "Фраза;URL1\nкупить слона;https://a.example/\n"
    )
    with pytest.raises(SerpError):
        import_serp_urls(project, source, phrase_column=0, engine="rambler")
