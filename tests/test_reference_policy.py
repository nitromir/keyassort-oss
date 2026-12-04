"""Reference-file policy (spec: test-reference-policy).

Исходники референсов не мутируются; frozen-копия предпочтительнее живой.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from keyassort.kap import KapProject
from conftest import REAL_KAP, _REFERENCE_CANDIDATES


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def test_frozen_reference_preferred() -> None:
    # frozen-копия предпочтительнее живого файла оракула
    frozen = _REFERENCE_CANDIDATES[0]
    if not frozen.is_file():
        pytest.skip(f"frozen reference missing: {frozen}")
    assert REAL_KAP == frozen


def test_reference_sources_not_mutated(tmp_path: Path) -> None:
    # работа suite идёт по копиям; sha256 исходников не меняется
    sources = [path for path in _REFERENCE_CANDIDATES if path.is_file()]
    assert sources, "no reference candidates present"
    before = {path: _sha256(path) for path in sources}
    work = tmp_path / "copy.kap"
    shutil.copy2(REAL_KAP, work)
    with KapProject(work, readonly=False) as project:
        project.connection.execute(
            "UPDATE Properties SET PropertyValue = PropertyValue WHERE 1 = 0"
        )
    after = {path: _sha256(path) for path in sources}
    assert before == after
