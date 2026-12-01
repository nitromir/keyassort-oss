"""Validation, language detection and split tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from _kap_fixture import add_dangling_group
from keyassort import languages
from keyassort.kap import KapProject


def _group_id(project: KapProject, name: str) -> int:
    return next(group.id for group in project.groups() if group.name == name)


def test_validate_clean_project(project: KapProject) -> None:
    report = project.validate()
    assert report["integrity_check"] == "ok"
    assert report["foreign_key_check"] == []
    assert report["dangling_parents"] == 0
    assert report["invalid_phrase_ids"] == 0
    assert report["counts"]["groups"] == 6
    assert report["counts"]["phrases"] == 17
    assert report["ok"] is True
    assert report["empty_groups"] == 1
    assert any("empty groups" in warning for warning in report["warnings"])


def test_validate_detects_dangling_parent(kap_path: Path) -> None:
    add_dangling_group(kap_path)
    with KapProject(kap_path) as project:
        report = project.validate()
        assert report["ok"] is False
        assert report["dangling_parents"] == 1
        assert report["dangling_parent_ids"]
        assert any("dangling parents" in problem for problem in report["problems"])


def test_validate_detects_invalid_phrase_id(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        project.connection.execute(
            "UPDATE ResTable SET PhraseID = 999999 WHERE parentID = ? AND isGroup = 0",
            (_group_id(project, "agency"),),
        )
        report = project.validate()
        assert report["invalid_phrase_ids"] == 12
        assert report["ok"] is False


def test_validate_reports_invariants(project: KapProject) -> None:
    report = project.validate()
    assert report["invariants"]["ok"] is True
    project.connection.execute("UPDATE ResTable SET BackColor = 5 WHERE isGroup = 1")
    report = project.validate()
    assert report["invariants"]["back_color_not_minus_one"] == 6
    assert any("back_color" in warning for warning in report["warnings"])
    # cosmetic deviations do not fail validation
    assert report["ok"] is True


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("レンタル 管理アプリ", "ja"),
        ("顧客管理ソフト", "ja"),
        ("고객 관리", "ko"),
        ("услуги для бизнеса", "ru"),
        ("послуги для бізнесу", "uk"),
        ("crm für agentur", "de"),
        ("gestión de clientes", "es"),
        ("crm software", "en"),
        ("", "en"),
    ],
)
def test_detect_language(name: str, expected: str) -> None:
    assert languages.detect_language(name, {}) == expected


def test_detect_language_uses_phrase_counts() -> None:
    assert languages.detect_language("agency tools", {"de": 10, "en": 1}) == "de"
    assert languages.detect_language("agency tools", {"de": 10, "en": 10}) == "en"


def test_detect_script() -> None:
    assert languages.detect_script("abc") == "lat"
    assert languages.detect_script("абв") == "cyr"
    assert languages.detect_script("あ") == "ja"
    assert languages.detect_script("한") == "ko"
    assert languages.detect_script("123") == "other"


def test_plan_split_threshold() -> None:
    info = languages.GroupLanguageInfo(
        id=1, name="agency", parent_id=10, assigned="en", counts={"en": 6, "de": 6}
    )
    plans = languages.plan_split([info], min_phrases=5)
    assert len(plans) == 1
    assert plans[0].targets == {"de": 6}
    assert plans[0].new_group_name("de") == "agency [DE]"
    assert languages.plan_split([info], min_phrases=7) == []


def test_plan_split_keeps_small_slices() -> None:
    info = languages.GroupLanguageInfo(
        id=1, name="agency", parent_id=10, assigned="en", counts={"en": 20, "de": 3, "ru": 5}
    )
    plans = languages.plan_split([info], min_phrases=5)
    assert plans[0].targets == {"ru": 5}


def test_split_mixed_languages(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        before = project.stats()
        summary = project.split_mixed_languages(min_phrases=5)
        assert summary["groups_split"] == 1
        assert summary["groups_created"] == 1
        assert summary["phrases_moved"] == 6
        assert list(summary["created_categories"]) == ["de"]
        assert Path(summary["backup"]).exists()
        after = project.stats()
        assert after["phrases"] == before["phrases"]
        assert after["groups"] == before["groups"] + 2  # category + subgroup
        german = next(group for group in project.groups() if group.name == "НЕМЕЦКИЙ")
        subgroup = project.groups(parent_id=german.id)[0]
        assert subgroup.name == "agency [DE]"
        assert subgroup.phrase_count == 6
        agency = _group_id(project, "agency")
        assert project.group(agency).phrase_count == 6
        assert {phrase.language for phrase in project.phrases(group_id=agency)} == {"en"}
        assert project.validate()["ok"] is True


def test_split_is_idempotent(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        project.split_mixed_languages(min_phrases=5)
        second = project.split_mixed_languages(min_phrases=5)
        assert second["groups_split"] == 0
        assert second["phrases_moved"] == 0


def test_split_without_categories(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        english = _group_id(project, "АНГЛИЙСКИЙ")
        russian = _group_id(project, "РУССКИЙ")
        # Drop the language categories: groups become top level again.
        project.move_group(english, 0)
        project.move_group(russian, 0)
        agency = _group_id(project, "agency")
        project.move_group(agency, 0)
        project.rename_group(english, "EN")
        project.rename_group(russian, "RU")
        summary = project.split_mixed_languages(min_phrases=5)
        assert summary["groups_split"] == 1
        assert summary["created_categories"] == {}
        subgroup = next(
            group for group in project.groups() if group.name == "agency [DE]"
        )
        assert subgroup.parent_id == 0
        assert subgroup.phrase_count == 6


def test_organize_by_language_dry_run(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        agency = _group_id(project, "agency")
        project.move_group(agency, 0)
        summary = project.organize_by_language(dry_run=True)
        assert summary["groups"] == 1
        assert summary["dry_run"] is True
        assert summary["moves"][0]["group_id"] == agency
        assert project.group(agency).parent_id == 0


def test_organize_by_language(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        english = _group_id(project, "АНГЛИЙСКИЙ")
        agency = _group_id(project, "agency")
        project.move_group(agency, 0)
        project.rename_group(english, "EN")
        summary = project.organize_by_language()
        assert summary["moved"] >= 1
        english = next(group for group in project.groups() if group.name == "АНГЛИЙСКИЙ")
        assert agency in {group.id for group in project.groups(parent_id=english.id)}
        assert project.validate()["ok"] is True
