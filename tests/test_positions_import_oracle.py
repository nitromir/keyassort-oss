"""T-12: импорт позиций — новая колонка, дата без времени, Cluster=-1."""

from __future__ import annotations

from pathlib import Path

from keyassort.crypto import encrypt
from keyassort.formats import import_positions
from keyassort.positions import PositionColumn, PositionStore

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "docs" / "audit" / "sources" / "samples"


def test_positions_create_column_and_date_without_time(tmp_path, project):
    source = tmp_path / "positions.csv"
    source.write_text(
        "Ключевое слово;05.05.2023;04.05.2023\n"
        "купить слона;5;7\n"
        "слон цена;3;\n",
        encoding="utf-8",
    )
    columns_before = project.connection.execute(
        "SELECT count(*) FROM sqlite_master WHERE name = 'ColumnsSettings'"
    ).fetchone()[0]
    written = import_positions(project, source, create_column=True)
    assert written == 3
    column = project.connection.execute(
        "SELECT NameIn, TOP, URL FROM PositionColumnsSettings"
    ).fetchone()
    assert tuple(column) == ("Импорт позиций", 10, "")
    # Регистрация колонки проверяется отдельным тестом (реестр в фикстуре
    # отсутствует, поэтому строки ColumnsSettings здесь не появляются).
    columns_after = project.connection.execute(
        "SELECT count(*) FROM sqlite_master WHERE name = 'ColumnsSettings'"
    ).fetchone()[0]
    assert columns_after == columns_before

    dates = {
        str(row[0])
        for row in project.connection.execute("SELECT DISTINCT Date FROM Positions")
    }
    assert dates == {"2023-05-04", "2023-05-05"}
    assert all(" 00:00:00" not in value for value in dates)
    assert project.connection.execute(
        "SELECT count(*) FROM Positions WHERE URLID IS NULL"
    ).fetchone()[0] == 3


def test_positions_new_phrase_is_cluster_minus_one(tmp_path, project):
    baseline = int(
        project.connection.execute(
            "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases WHERE Cluster = -1"
        ).fetchone()[0]
    )
    source = tmp_path / "positions.csv"
    source.write_text(
        "Ключевое слово;01.02.2024\nнов купить слона;9\n", encoding="utf-8"
    )
    assert import_positions(project, source, create_column=True) == 1
    row = project.connection.execute(
        "SELECT Id, Cluster, Visible, idTab, SortOrder FROM Phrases WHERE Phrase = ?",
        (encrypt("нов купить слона"),),
    ).fetchone()
    assert row is not None
    assert int(row["Cluster"]) == -1
    assert int(row["Visible"]) == 1
    assert int(row["idTab"]) == 1
    assert int(row["SortOrder"]) == baseline + 1
    assert project.connection.execute(
        "SELECT count(*) FROM ResTable WHERE PhraseID = ?", (row["Id"],)
    ).fetchone()[0] == 0
    assert project.validate()["ok"] is True


def test_positions_repeat_updates_value_and_keeps_urlid(tmp_path, project):
    first = tmp_path / "first.csv"
    first.write_text(
        "Ключевое слово;05.05.2023\nкупить слона;5\n", encoding="utf-8"
    )
    assert import_positions(project, first, create_column=True) == 1
    row_id = int(project.connection.execute("SELECT id FROM Positions").fetchone()[0])
    with project._lock:
        project.connection.execute(
            "UPDATE Positions SET URLID = 99 WHERE id = ?", (row_id,)
        )
    second = tmp_path / "second.csv"
    second.write_text(
        "Ключевое слово;05.05.2023\nкупить слона;2\n", encoding="utf-8"
    )
    assert import_positions(project, second, replace=True) == 1
    row = project.connection.execute(
        "SELECT Value, URLID FROM Positions WHERE id = ?", (row_id,)
    ).fetchone()
    assert int(row["Value"]) == 2
    assert row["URLID"] == 99


def test_positions_vendor_csv_dates_have_no_time(project):
    PositionStore(project).add_column(PositionColumn(name="CPS_1", top=100))
    assert import_positions(project, SAMPLES / "1.csv") == 1556
    bad = project.connection.execute(
        "SELECT count(*) FROM Positions WHERE Date LIKE '% 00:00:00'"
    ).fetchone()[0]
    assert bad == 0
    new_phrases = project.connection.execute(
        "SELECT count(*) FROM Phrases WHERE Cluster = -1 AND Visible = 1"
    ).fetchone()[0]
    assert new_phrases >= 389


def test_position_store_import_history_create_column(tmp_path, project):
    source = tmp_path / "positions.csv"
    source.write_text(
        "Ключевое слово;05.05.2023\nкупить слона;5\n", encoding="utf-8"
    )
    assert (
        PositionStore(project).import_history(
            source,
            create_column=True,
            new_column_name="Новая колонка",
            new_top=20,
            new_url="https://yandex.ru",
        )
        == 1
    )
    column = project.connection.execute(
        "SELECT NameIn, TOP, URL FROM PositionColumnsSettings"
    ).fetchone()
    assert tuple(column) == ("Новая колонка", 20, "https://yandex.ru")
    assert project.connection.execute(
        "SELECT Date FROM Positions"
    ).fetchone()[0] == "2023-05-05"
