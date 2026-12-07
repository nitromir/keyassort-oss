"""Shared pytest fixtures for keyassort-oss.

The suite never touches the reference ``bozzone.kap``: it is copied to a
temporary directory first.  Most tests run against a synthetic project built
from the real KeyAssort schema (see ``_kap_fixture.py``).
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from keyassort.kap import KapProject  # noqa: E402
from _kap_fixture import build_project  # noqa: E402

#: Reference project used for compatibility tests when it is available.
#: Prefer the frozen oracle copy over a live working project: the latter can
#: be autosaved by the oracle UI and change its root SortOrder mid-suite.
_REFERENCE_CANDIDATES = (
    Path("D:/Temp/ka-ui-test/bozzone-ref.kap"),
    ROOT.parent / "vikna-apk" / "docs" / "keyword-research" / "bozzone.kap",
)
REAL_KAP = next(
    (path for path in _REFERENCE_CANDIDATES if path.is_file()),
    _REFERENCE_CANDIDATES[-1],
)
# frozen-референс предпочтительнее живого; fallback — с явной пометкой в логе
if REAL_KAP.name != "bozzone-ref.kap":
    import warnings

    warnings.warn(
        f"frozen reference bozzone-ref.kap not found, falling back to {REAL_KAP}",
        stacklevel=1,
    )


@pytest.fixture(autouse=True)
def _content_fake_enabled(monkeypatch):
    """Lifecycle tests use the deterministic reader; production hides it."""
    monkeypatch.setenv("KEYASSORT_CONTENT_FAKE", "1")


@pytest.fixture()
def kap_path(tmp_path: Path) -> Path:
    """Path to a freshly built synthetic ``.kap`` project."""
    return build_project(tmp_path / "sample.kap")


@pytest.fixture()
def project(kap_path: Path):
    """An open read/write :class:`KapProject` for the synthetic project."""
    with KapProject(kap_path) as instance:
        yield instance


@pytest.fixture()
def readonly_project(kap_path: Path):
    """An open read-only :class:`KapProject` for the synthetic project."""
    with KapProject(kap_path, readonly=True) as instance:
        yield instance


@pytest.fixture(scope="session")
def real_kap_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A writable temporary copy of the reference project (skipped if absent)."""
    if not REAL_KAP.exists():
        pytest.skip(f"reference project not found: {REAL_KAP}")
    target = tmp_path_factory.mktemp("real") / "bozzone.kap"
    shutil.copy2(REAL_KAP, target)
    return target
