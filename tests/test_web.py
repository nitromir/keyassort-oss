"""Functional tests for the local web UI (:mod:`keyassort.web.app`).

The tests always work on a temporary copy of a real ``.kap`` project: the
source file is never modified.  Point ``KEYASSORT_TEST_KAP`` at a project file
to use a specific sample; otherwise the usual locations are probed.
"""

from __future__ import annotations

import html
import os
import shutil
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("keyassort.kap", reason="keyassort.kap.KapProject is not available yet")
pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort.kap import KapProject  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]

_ENV_KAP = os.environ.get("KEYASSORT_TEST_KAP", "").strip()


def _candidates() -> list[Path]:
    candidates: list[Path] = []
    if _ENV_KAP:
        candidates.append(Path(_ENV_KAP))
    candidates.extend(
        [
            PROJECT_ROOT / "examples" / "bozzone.kap",
            PROJECT_ROOT / "docs" / "keyword-research" / "bozzone.kap",
            PROJECT_ROOT.parent / "vikna-apk" / "docs" / "keyword-research" / "bozzone.kap",
        ]
    )
    candidates.extend(sorted((PROJECT_ROOT / "examples").glob("*.kap")))
    candidates.extend(sorted((PROJECT_ROOT.parent).glob("*/docs/keyword-research/*.kap")))
    return candidates


def _find_kap() -> Path:
    for candidate in _candidates():
        if candidate.is_file():
            return candidate
    pytest.skip("no .kap sample found; set KEYASSORT_TEST_KAP to a project file")


@pytest.fixture(scope="session")
def kap_source() -> Path:
    return _find_kap()


@pytest.fixture()
def project_path(tmp_path: Path, kap_source: Path) -> Path:
    target = tmp_path / kap_source.name
    shutil.copy2(kap_source, target)
    return target


@pytest.fixture()
def client(project_path: Path) -> Iterator[TestClient]:
    app = create_app(project_path)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def readonly_client(project_path: Path) -> Iterator[TestClient]:
    app = create_app(project_path, readonly=True)
    with TestClient(app) as test_client:
        yield test_client


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _walk(nodes) -> Iterator[object]:
    for node in nodes or []:
        yield node
        yield from _walk(getattr(node, "children", None))


def _tree(project_path: Path, tab: str = "results") -> list:
    with KapProject(str(project_path), readonly=True) as project:
        return list(project.tree(tab))


def _group_with_phrases(project_path: Path, tab: str = "results") -> tuple[int, str]:
    for node in _walk(_tree(project_path, tab)):
        if getattr(node, "phrase_count", 0):
            return int(node.id), str(node.name)
    raise AssertionError("sample project has no group with phrases")


def _group_names(project_path: Path, tab: str = "results") -> dict[int, str]:
    return {int(node.id): str(node.name) for node in _walk(_tree(project_path, tab))}


def _group_ids(project_path: Path, tab: str = "results") -> set[int]:
    return set(_group_names(project_path, tab))


def _project_group(project_path: Path, group_id: int):
    with KapProject(str(project_path), readonly=True) as project:
        return project.group(group_id)


def _phrases(project_path: Path, group_id: int) -> list:
    with KapProject(str(project_path), readonly=True) as project:
        return list(project.phrases(group_id, None, 50, 0))


def _create_group(client: TestClient, name: str, parent_id: int = 0, tab: str = "results") -> int:
    response = client.post(
        "/groups",
        data={"name": name, "parent_id": str(parent_id), "tab": tab, "next": "/tree?tab=" + tab},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    location = response.headers["location"]
    assert location.startswith("/groups/"), location
    return int(location.rsplit("/", 1)[-1])


# ---------------------------------------------------------------------------
# read-only pages
# ---------------------------------------------------------------------------


def test_overview(client: TestClient, project_path: Path) -> None:
    response = client.get("/")
    assert response.status_code == 200
    body = response.text
    assert "Обзор проекта" in body
    assert project_path.name in body
    assert "Целостность" in body
    assert "Экспорт" in body
    assert "/static/app.css" in body


def test_tree_results(client: TestClient, project_path: Path) -> None:
    response = client.get("/tree?tab=results")
    assert response.status_code == 200
    assert "Дерево групп" in response.text
    names = _group_names(project_path, "results")
    assert names, "sample project has no result groups"
    sample = next(iter(names.values()))
    assert html.escape(sample) in response.text


def test_tree_clusters(client: TestClient, project_path: Path) -> None:
    response = client.get("/tree?tab=clusters")
    assert response.status_code == 200
    assert "Кластеры" in response.text


def test_niche_page(client: TestClient) -> None:
    response = client.get("/niche?engine=google")
    assert response.status_code == 200
    assert "Топ тематики" in response.text
    assert "Google" in response.text


def test_tree_unknown_tab(client: TestClient) -> None:
    response = client.get("/tree?tab=nope")
    assert response.status_code == 400
    assert "Неизвестная вкладка" in response.text


def test_group_page(client: TestClient, project_path: Path) -> None:
    group_id, name = _group_with_phrases(project_path)
    response = client.get(f"/groups/{group_id}")
    assert response.status_code == 200
    body = response.text
    assert html.escape(name) in body
    assert f"#{group_id}" in body
    assert "Фразы" in body
    assert "Переименовать" in body
    assert "Переместить" in body


def test_group_page_unknown_id(client: TestClient) -> None:
    response = client.get("/groups/999999999")
    assert response.status_code == 404
    assert "не найдена" in response.text


def test_cluster_group_page(client: TestClient, project_path: Path) -> None:
    with KapProject(str(project_path), readonly=True) as project:
        clusters = list(project.groups(None, "clusters"))
    if not clusters:
        pytest.skip("sample project has no clusters")
    cluster = clusters[0]
    response = client.get(f"/groups/{cluster.id}?tab=clusters")
    assert response.status_code == 200
    body = response.text
    assert html.escape(str(cluster.name)) in body
    assert "Кластеры" in body
    assert "Добавить фразу" not in body


def test_group_phrases_fragment(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    response = client.get(
        f"/groups/{group_id}/phrases?page=1&limit=5",
        headers={"X-Requested-With": "fetch"},
    )
    assert response.status_code == 200
    body = response.text
    assert "<html" not in body.lower()
    assert 'id="phrases-panel"' in body


def test_group_phrases_pagination(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    first = client.get(
        f"/groups/{group_id}/phrases?page=1&limit=3",
        headers={"X-Requested-With": "fetch"},
    )
    second = client.get(
        f"/groups/{group_id}/phrases?page=2&limit=3",
        headers={"X-Requested-With": "fetch"},
    )
    assert first.status_code == 200 and second.status_code == 200
    assert first.text != second.text
    rows = _phrases(project_path, group_id)
    assert rows, "expected phrases in the sample group"
    assert html.escape(rows[0].text) in first.text


def test_group_search_within_group(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    rows = _phrases(project_path, group_id)
    text = rows[0].text
    needle = max((word for word in text.split() if len(word) >= 3), key=len, default=text)
    response = client.get(f"/groups/{group_id}/phrases?search={needle}")
    assert response.status_code == 200
    assert html.escape(needle) in response.text


def test_global_search(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    rows = _phrases(project_path, group_id)
    text = rows[0].text
    needle = max((word for word in text.split() if len(word) >= 3), key=len, default=text)
    response = client.get("/search", params={"q": needle})
    assert response.status_code == 200
    body = response.text
    assert "Глобальный поиск" in body
    assert html.escape(needle) in body


def test_global_search_empty_query(client: TestClient) -> None:
    response = client.get("/search")
    assert response.status_code == 200
    assert "Глобальный поиск" in response.text


def test_static_assets(client: TestClient) -> None:
    css = client.get("/static/app.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]


# ---------------------------------------------------------------------------
# group writes
# ---------------------------------------------------------------------------


def test_create_group(client: TestClient, project_path: Path) -> None:
    name = "Тестовая группа QA"
    response = client.post(
        "/groups",
        data={"name": name, "parent_id": "0", "tab": "results", "next": "/tree?tab=results"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "создана" in response.text
    assert name in _group_names(project_path).values()


def test_create_group_empty_name(client: TestClient, project_path: Path) -> None:
    before = _group_ids(project_path)
    response = client.post(
        "/groups",
        data={"name": "   ", "parent_id": "0", "tab": "results", "next": "/tree?tab=results"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "не может быть пустым" in response.text
    assert _group_ids(project_path) == before


def test_rename_group(client: TestClient, project_path: Path) -> None:
    group_id = _create_group(client, "Старое имя")
    response = client.post(
        f"/groups/{group_id}/rename",
        data={"name": "Новое имя QA", "next": f"/groups/{group_id}"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "переименована" in response.text
    assert _project_group(project_path, group_id).name == "Новое имя QA"


def test_move_group(client: TestClient, project_path: Path) -> None:
    parent_id = _create_group(client, "Родитель QA")
    child_id = _create_group(client, "Потомок QA")
    response = client.post(
        f"/groups/{child_id}/move",
        data={"new_parent_id": str(parent_id), "next": f"/groups/{child_id}"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "перемещена" in response.text
    assert int(_project_group(project_path, child_id).parent_id) == parent_id


def test_delete_empty_group(client: TestClient, project_path: Path) -> None:
    group_id = _create_group(client, "Удаляемая QA")
    response = client.post(
        f"/groups/{group_id}/delete",
        data={"next": "/tree?tab=results"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "удалена" in response.text
    assert group_id not in _group_ids(project_path)


def test_delete_non_empty_group_needs_recursive(client: TestClient, project_path: Path) -> None:
    group_id = _create_group(client, "С фразой QA")
    client.post(
        "/phrases",
        data={"group_id": str(group_id), "text": "проверочная фраза", "next": f"/groups/{group_id}"},
        follow_redirects=True,
    )
    assert _phrases(project_path, group_id), "phrase was not added"

    refused = client.post(
        f"/groups/{group_id}/delete",
        data={"next": "/tree?tab=results"},
        follow_redirects=True,
    )
    assert refused.status_code == 200
    assert group_id in _group_ids(project_path), "non-recursive delete must refuse a non-empty group"

    deleted = client.post(
        f"/groups/{group_id}/delete",
        data={"recursive": "1", "next": "/tree?tab=results"},
        follow_redirects=True,
    )
    assert deleted.status_code == 200
    assert "удалена" in deleted.text
    assert group_id not in _group_ids(project_path)


# ---------------------------------------------------------------------------
# phrase writes
# ---------------------------------------------------------------------------


def test_add_phrase(client: TestClient, project_path: Path) -> None:
    group_id = _create_group(client, "Группа для фраз QA")
    text = "купить пластиковые окна недорого"
    response = client.post(
        "/phrases",
        data={"group_id": str(group_id), "text": text, "next": f"/groups/{group_id}"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Фраза добавлена" in response.text
    texts = [phrase.text for phrase in _phrases(project_path, group_id)]
    assert text in texts


def test_delete_phrase(client: TestClient, project_path: Path) -> None:
    group_id = _create_group(client, "Группа удаления фраз QA")
    client.post(
        "/phrases",
        data={"group_id": str(group_id), "text": "фраза на удаление", "next": f"/groups/{group_id}"},
        follow_redirects=True,
    )
    phrase = _phrases(project_path, group_id)[0]
    response = client.post(
        f"/phrases/{phrase.row_id}/delete",
        data={"group_id": str(group_id), "next": f"/groups/{group_id}"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Фраза удалена" in response.text
    assert not _phrases(project_path, group_id)


def test_move_phrase(client: TestClient, project_path: Path) -> None:
    source_id = _create_group(client, "Источник QA")
    target_id = _create_group(client, "Цель QA")
    client.post(
        "/phrases",
        data={"group_id": str(source_id), "text": "перемещаемая фраза", "next": f"/groups/{source_id}"},
        follow_redirects=True,
    )
    phrase = _phrases(project_path, source_id)[0]
    response = client.post(
        f"/phrases/{phrase.row_id}/move",
        data={
            "group_id": str(source_id),
            "new_group_id": str(target_id),
            "next": f"/groups/{source_id}",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Фраза перемещена" in response.text
    moved = _phrases(project_path, target_id)
    assert [item.text for item in moved] == ["перемещаемая фраза"]


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------


def test_export_csv(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    response = client.get(f"/export.csv?group_id={group_id}")
    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    assert len(response.content) > 0
    text = response.content.decode("utf-8-sig")
    assert text.strip(), "exported CSV is empty"


def test_export_csv_all(client: TestClient) -> None:
    response = client.get("/export.csv")
    assert response.status_code == 200
    assert len(response.content) > 0


def test_export_xlsx(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    response = client.get(f"/export.xlsx?group_id={group_id}")
    assert response.status_code == 200
    assert "spreadsheetml" in response.headers["content-type"]
    assert response.content[:2] == b"PK", "XLSX payload is not a zip archive"


# ---------------------------------------------------------------------------
# read-only mode and safety
# ---------------------------------------------------------------------------


def test_readonly_pages(readonly_client: TestClient, project_path: Path) -> None:
    assert readonly_client.get("/").status_code == 200
    assert readonly_client.get("/tree?tab=results").status_code == 200
    group_id, _name = _group_with_phrases(project_path)
    assert readonly_client.get(f"/groups/{group_id}").status_code == 200
    tree = readonly_client.get("/tree?tab=results").text
    assert "Только чтение" in tree
    assert "Создать группу" not in tree


def test_readonly_blocks_writes(readonly_client: TestClient, project_path: Path) -> None:
    before = _group_ids(project_path)
    response = readonly_client.post(
        "/groups",
        data={"name": "Не должно появиться", "parent_id": "0", "tab": "results"},
    )
    assert response.status_code == 403
    assert "только для чтения" in response.text
    assert _group_ids(project_path) == before


def test_source_project_is_not_modified(client: TestClient, kap_source: Path) -> None:
    before = kap_source.stat()
    client.post(
        "/groups",
        data={"name": "Проверка источника", "parent_id": "0", "tab": "results"},
        follow_redirects=True,
    )
    after = kap_source.stat()
    assert (before.st_size, before.st_mtime) == (after.st_size, after.st_mtime)
