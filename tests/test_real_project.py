"""Compatibility tests against the reference ``bozzone.kap`` project.

The reference file is copied to a temporary directory before it is opened, so
the original is never modified.  These tests are skipped when the file is not
available (for example on a fresh checkout without the research data).
"""

from __future__ import annotations

import shutil
from pathlib import Path

from keyassort import crypto
from keyassort.kap import KapProject

def test_real_project_reads(real_kap_path: Path) -> None:
    with KapProject(real_kap_path, readonly=True) as project:
        info = project.info()
        assert info.counts["groups"] > 0
        assert info.counts["phrases"] > 0
        assert info.counts["clusters"] > 0
        assert info.version

        roots = project.tree()
        assert roots
        assert all(root.name for root in roots)
        assert any(root.name.isupper() for root in roots)

        stats = project.stats()
        assert stats["groups"] == info.counts["groups"]
        assert stats["phrases"] == info.counts["phrases"]
        assert stats["languages"]

        report = project.validate()
        assert report["integrity_check"] == "ok"
        assert report["foreign_key_check"] == []
        assert report["ok"] is True

        cluster_tree = project.tree(tab="clusters")
        assert cluster_tree


def test_real_project_phrases_are_decrypted(real_kap_path: Path) -> None:
    with KapProject(real_kap_path, readonly=True) as project:
        phrases = project.phrases(limit=5)
        assert phrases
        for phrase in phrases:
            assert phrase.text.strip()
            assert crypto.decrypt(crypto.encrypt(phrase.text)) == phrase.text
            assert phrase.phrase_id > 0
        found = project.phrases(search="crm", limit=3)
        assert all("crm" in phrase.text.casefold() for phrase in found)


def test_real_project_write_cycle(tmp_path: Path, real_kap_path: Path) -> None:
    target = tmp_path / "copy.kap"
    shutil.copy2(real_kap_path, target)
    with KapProject(target) as project:
        before = project.stats()
        group_id = project.create_group("keyassort-oss test", 0)
        assert project.group(group_id).name == "keyassort-oss test"
        row_id = project.add_phrase(group_id, "test keyword from keyassort-oss")
        assert project.phrases(group_id=group_id)[0].text == "test keyword from keyassort-oss"
        project.delete_phrase(row_id)
        project.delete_group(group_id)
        after = project.stats()
        assert after["groups"] == before["groups"]
        assert after["phrases"] == before["phrases"]
        assert project.validate()["ok"] is True
        assert list(tmp_path.glob("copy.kap.bak-*"))
