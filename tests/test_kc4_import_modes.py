"""T-09: KC4 — три режима, выбор групп, движки, idKK, повторный импорт."""

from __future__ import annotations

import gzip
import sqlite3
from pathlib import Path

import pytest

from keyassort.crypto import decrypt, encrypt
from keyassort.formats import FormatError, import_kc4
from keyassort.kap import KapProject
from _kap_fixture import build_project

FIXTURE_KC4 = Path(__file__).resolve().parent / "fixtures" / "kc4" / "project.kc4"


def build_kc4(path: Path, *, unknown_engine: bool = False) -> Path:
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE Groups (Id INTEGER PRIMARY KEY, ParentId INTEGER, Name BLOB)"
        )
        conn.execute(
            "INSERT INTO Groups (Id, ParentId, Name) VALUES (1, 0, ?)",
            ("Категория".encode("utf-8"),),
        )
        conn.execute(
            "INSERT INTO Groups (Id, ParentId, Name) VALUES (2, 1, ?)",
            (gzip.compress("Подкатегория".encode("utf-8")),),
        )
        conn.execute(
            "CREATE TABLE Keywords (Id INTEGER PRIMARY KEY, Keyword BLOB, GroupId INTEGER, "
            "P_N1 REAL, P_N2 REAL)"
        )
        conn.execute(
            "INSERT INTO Keywords (Id, Keyword, GroupId, P_N1, P_N2) VALUES (1, ?, 2, 100, 500)",
            (gzip.compress("купить слона".encode("utf-8")),),
        )
        conn.execute(
            "INSERT INTO Keywords (Id, Keyword, GroupId, P_N1, P_N2) VALUES (2, ?, 1, 10, 20)",
            ("слон цена".encode("utf-8"),),
        )
        conn.execute("CREATE TABLE SearchEngines (Id INTEGER PRIMARY KEY, Name TEXT)")
        conn.execute("INSERT INTO SearchEngines (Id, Name) VALUES (1, 'Yandex')")
        conn.execute("INSERT INTO SearchEngines (Id, Name) VALUES (2, 'Google')")
        if unknown_engine:
            conn.execute("INSERT INTO SearchEngines (Id, Name) VALUES (3, 'Rambler')")
        conn.execute(
            "CREATE TABLE SerpUrls (KeywordId INTEGER, SearchEngineId INTEGER, "
            "Position INTEGER, Url BLOB)"
        )
        rows = [
            (1, 2, 1, "https://google.example/one"),
            (1, 2, 2, "https://google.example/two"),
            (1, 1, 1, "https://yandex.example/one"),
            (2, 2, 1, "https://google.example/three"),
        ]
        if unknown_engine:
            rows.append((1, 3, 1, "https://rambler.example/one"))
        conn.executemany(
            "INSERT INTO SerpUrls (KeywordId, SearchEngineId, Position, Url) VALUES (?, ?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()
    return path


def _target(tmp_path, name="target.kap"):
    return build_project(tmp_path / name)


def test_kc4_fixture_file_is_readable(tmp_path):
    from keyassort.formats import read_kc4

    assert FIXTURE_KC4.exists()
    imported = read_kc4(FIXTURE_KC4)
    assert imported.container == "sqlite"
    assert {phrase.text for phrase in imported.phrases} == {"купить слона", "слон цена"}
    with KapProject(_target(tmp_path)) as project:
        summary = import_kc4(project, FIXTURE_KC4, mode="right")
        assert summary["groups"] == 2
        assert summary["phrases"] == 2
        assert summary["serp_rows"] == 4


def test_kc4_one_list_writes_only_phrases(tmp_path):
    source = build_kc4(tmp_path / "project.kc4")
    with KapProject(_target(tmp_path)) as project:
        groups_before = project.connection.execute(
            "SELECT count(*) FROM ResTable WHERE isGroup = 1"
        ).fetchone()[0]
        summary = import_kc4(project, source, mode="one_list")
        assert summary["mode"] == "one_list"
        assert summary["groups"] == 0
        assert summary["phrases"] == 2
        assert project.connection.execute(
            "SELECT count(*) FROM ResTable WHERE isGroup = 1"
        ).fetchone()[0] == groups_before
        rows = project.connection.execute(
            "SELECT Phrase, Cluster, Visible, idTab FROM Phrases"
        ).fetchall()
        texts = {decrypt(row["Phrase"]): row for row in rows}
        phrase = texts["купить слона"]
        assert int(phrase["Cluster"]) == 0
        assert int(phrase["Visible"]) == 1
        assert int(phrase["idTab"]) == 1
        assert project.connection.execute(
            "SELECT count(*) FROM Phrases WHERE Cluster = -1 AND Visible = 0 "
            "AND Phrase IN (?, ?)",
            (encrypt("купить слона"), encrypt("слон цена")),
        ).fetchone()[0] == 0


def test_kc4_left_mode_writes_clusters(tmp_path):
    source = build_kc4(tmp_path / "project.kc4")
    with KapProject(_target(tmp_path)) as project:
        summary = import_kc4(project, source, mode="left")
        assert summary["groups"] == 2
        assert summary["phrases_added"] == 2
        clusters = {
            decrypt(row["Name"]): int(row["Id"])
            for row in project.connection.execute("SELECT Id, Name FROM Clusters")
        }
        assert "Категория" in clusters and "Подкатегория" in clusters
        sub = clusters["Подкатегория"]
        phrase = project.connection.execute(
            "SELECT Cluster, Visible FROM Phrases WHERE Phrase = ?",
            (encrypt("купить слона"),),
        ).fetchone()
        assert int(phrase["Cluster"]) == sub
        assert int(phrase["Visible"]) == 1
        assert project.connection.execute(
            "SELECT count(*) FROM ResTable WHERE isGroup = 0 AND PhraseID IN "
            "(SELECT Id FROM Phrases WHERE Phrase IN (?, ?))",
            (encrypt("купить слона"), encrypt("слон цена")),
        ).fetchone()[0] == 0
        assert project.validate()["ok"] is True


def test_kc4_right_mode_is_default_and_idempotent(tmp_path):
    source = build_kc4(tmp_path / "project.kc4")
    with KapProject(_target(tmp_path)) as project:
        summary = import_kc4(project, source, 0)
        assert summary["mode"] == "right"
        assert summary["groups"] == 2
        assert summary["phrases"] == 2
        leaves = project.connection.execute(
            "SELECT count(*) FROM ResTable WHERE isGroup = 0 AND PhraseID IN "
            "(SELECT Id FROM Phrases WHERE Phrase IN (?, ?))",
            (encrypt("купить слона"), encrypt("слон цена")),
        ).fetchone()[0]
        assert leaves == 2
        master = project.connection.execute(
            "SELECT Cluster, Visible FROM Phrases WHERE Phrase = ?",
            (encrypt("купить слона"),),
        ).fetchone()
        assert int(master["Cluster"]) == -1 and int(master["Visible"]) == 0

        again = import_kc4(project, source)
        assert again["groups"] == 0
        assert again["phrases"] == 2
        assert again["serp_rows"] == 0
        assert project.connection.execute(
            "SELECT count(*) FROM ResTable WHERE isGroup = 0 AND PhraseID IN "
            "(SELECT Id FROM Phrases WHERE Phrase IN (?, ?))",
            (encrypt("купить слона"), encrypt("слон цена")),
        ).fetchone()[0] == 2
        assert project.validate()["ok"] is True


def test_kc4_group_selection_imports_descendants_only(tmp_path):
    source = build_kc4(tmp_path / "project.kc4")
    with KapProject(_target(tmp_path)) as project:
        summary = import_kc4(project, source, mode="left", group_ids=[2])
        assert summary["groups"] == 1
        assert summary["phrases"] == 1
        names = {
            decrypt(row["Name"])
            for row in project.connection.execute("SELECT Name FROM Clusters")
        }
        assert "Подкатегория" in names
        assert "Категория" not in names
        # Фраза из невыбранной группы 1 не импортирована.
        assert project.connection.execute(
            "SELECT count(*) FROM Phrases WHERE Phrase = ?", (encrypt("слон цена"),)
        ).fetchone()[0] == 0


def test_kc4_engine_map_and_unknown_engine(tmp_path):
    source = build_kc4(tmp_path / "project.kc4", unknown_engine=True)
    with KapProject(_target(tmp_path)) as project:
        summary = import_kc4(project, source, engine_map={"Rambler": "yandex"})
        assert not any("Rambler" in warning for warning in summary["warnings"])
        phrase_id = project.connection.execute(
            "SELECT Id FROM Phrases WHERE Phrase = ?", (encrypt("купить слона"),)
        ).fetchone()[0]
        engines = {
            int(row[0])
            for row in project.connection.execute(
                "SELECT DISTINCT SearchSystem FROM SprUrls WHERE id_phrase = ?",
                (phrase_id,),
            )
        }
        assert engines == {1, 2}

    with KapProject(_target(tmp_path, "target2.kap")) as project:
        summary = import_kc4(project, source)
        assert any("Rambler" in warning for warning in summary["warnings"])
        phrase_id = project.connection.execute(
            "SELECT Id FROM Phrases WHERE Phrase = ?", (encrypt("купить слона"),)
        ).fetchone()[0]
        engines = {
            int(row[0])
            for row in project.connection.execute(
                "SELECT DISTINCT SearchSystem FROM SprUrls WHERE id_phrase = ?",
                (phrase_id,),
            )
        }
        assert engines == {1, 2}


def test_kc4_writes_idkk_and_update_params(tmp_path):
    source = build_kc4(tmp_path / "project.kc4")
    with KapProject(_target(tmp_path)) as project:
        project.add_left_phrases(["купить слона"])
        phrase_id = project.connection.execute(
            "SELECT Id FROM Phrases WHERE Phrase = ?", (encrypt("купить слона"),)
        ).fetchone()[0]
        with project._lock:
            project.connection.execute(
                "UPDATE ParValueImp SET P_N1 = 777 WHERE ID = ?", (phrase_id,)
            )
        import_kc4(project, source)
        assert project.connection.execute(
            "SELECT P_N1 FROM ParValueImp WHERE ID = ?", (phrase_id,)
        ).fetchone()[0] == 777
        assert project.connection.execute(
            "SELECT idKK FROM Phrases WHERE Id = ?", (phrase_id,)
        ).fetchone()[0] == 1

    with KapProject(_target(tmp_path, "target2.kap")) as project:
        project.add_left_phrases(["купить слона"])
        phrase_id = project.connection.execute(
            "SELECT Id FROM Phrases WHERE Phrase = ?", (encrypt("купить слона"),)
        ).fetchone()[0]
        with project._lock:
            project.connection.execute(
                "UPDATE ParValueImp SET P_N1 = 777 WHERE ID = ?", (phrase_id,)
            )
        import_kc4(project, source, update_params=True)
        assert project.connection.execute(
            "SELECT P_N1 FROM ParValueImp WHERE ID = ?", (phrase_id,)
        ).fetchone()[0] == 100


def test_kc4_update_serp_replaces_selected_engine(tmp_path):
    source = build_kc4(tmp_path / "project.kc4")
    with KapProject(_target(tmp_path)) as project:
        import_kc4(project, source)
        phrase_id = project.connection.execute(
            "SELECT Id FROM Phrases WHERE Phrase = ?", (encrypt("купить слона"),)
        ).fetchone()[0]
        with project._lock:
            project.connection.execute(
                "DELETE FROM SprUrls WHERE id_phrase = ? AND SearchSystem = 2",
                (phrase_id,),
            )
            project.connection.execute(
                "INSERT INTO UrlsAll (url, host) VALUES ('https://old.example/', 'old.example')"
            )
            url_id = project.connection.execute(
                "SELECT id FROM UrlsAll WHERE url = 'https://old.example/'"
            ).fetchone()[0]
            project.connection.execute(
                "INSERT INTO SprUrls (id_phrase, npp, id_url, SearchSystem) "
                "VALUES (?, 1, ?, 2)",
                (phrase_id, url_id),
            )
        import_kc4(project, source, update_serp=True)
        urls = [
            row[0]
            for row in project.connection.execute(
                "SELECT u.url FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
                "WHERE s.id_phrase = ? AND s.SearchSystem = 2 ORDER BY s.npp",
                (phrase_id,),
            )
        ]
        assert urls == ["https://google.example/one", "https://google.example/two"]


def test_kc4_unknown_mode_raises(tmp_path):
    source = build_kc4(tmp_path / "project.kc4")
    with KapProject(_target(tmp_path)) as project:
        with pytest.raises(FormatError):
            import_kc4(project, source, mode="sideways")
