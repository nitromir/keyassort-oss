"""CPU clustering of the frozen r5 rows into whole-group units."""

import json
import socket
from pathlib import Path

from keyassort.content_clusters import (
    CPU_GROUPING_VERSION,
    cluster_rows,
    jaccard,
    phrase_tokens,
)

# The saved r5 snapshot is 937 kB; the fixture keeps the 532 phrases the
# clustering actually reads, so the test travels with the repository.
FIXTURE = Path(__file__).parent / "fixtures" / "r5_rows.json"


def _rows() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_stop_words_and_normalization() -> None:
    assert phrase_tokens("Best Appointment Scheduling Software for Small Business") == {
        "appointment",
        "scheduling",
    }
    assert jaccard(frozenset({"a", "b"}), frozenset({"a", "b"})) == 1.0
    assert jaccard(frozenset({"a"}), frozenset({"b"})) == 0.0


def test_the_532_rows_become_few_hundred_whole_units() -> None:
    rows = _rows()
    assert len(rows) == 532
    units = cluster_rows(rows)
    assert 150 <= len(units) <= 250, len(units)
    members = [row_id for ids in units.values() for row_id in ids]
    # Every row sits in exactly one unit.
    assert len(members) == len(set(members)) == len(rows)
    assert set(members) == {int(row["rowId"]) for row in rows}
    # A unit is keyed by the local number of its pivot member.
    order = {int(row["rowId"]): number for number, row in enumerate(rows, start=1)}
    for number, ids in units.items():
        assert order[ids[0]] == number


def test_clustering_is_deterministic_and_needs_no_transport(monkeypatch) -> None:
    rows = _rows()

    def refuse(*args, **kwargs):
        raise AssertionError("clustering opened a socket")

    # Any transport call would have to reach the network; this one cannot.
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    assert cluster_rows(rows) == cluster_rows(rows)
    assert CPU_GROUPING_VERSION == "cpu-jaccard-1"


def test_a_lower_threshold_merges_and_a_higher_one_splits() -> None:
    rows = [
        {"rowId": 1, "text": "appointment scheduling calendar"},
        {"rowId": 2, "text": "appointment scheduling calendar booking"},
        {"rowId": 3, "text": "employee shift planning"},
    ]
    loose = cluster_rows(rows, threshold=0.5)
    tight = cluster_rows(rows, threshold=1.0)
    assert len(loose) == 2
    assert len(tight) == 3
