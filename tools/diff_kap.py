"""Differential dump/compare for two KeyAssort ``.kap`` projects.

The original KeyAssort is the oracle.  This tool normalises both databases to
decrypted, id-independent structures (cluster membership, group paths, phrase
metadata) and reports the exact differences.  It is the basis for the
"falsification" experiments in ``docs/behavior/``.

Usage::

    python tools/diff_kap.py oracle.kap ours.kap --what clusters
    python tools/diff_kap.py oracle.kap ours.kap --what all --json out.json

Exit code 0 means no differences, 1 means differences found, 2 means usage or
read error.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keyassort import crypto  # noqa: E402
from keyassort.kap import KapProject  # noqa: E402


def _decrypt(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    if not text:
        return ""
    try:
        return crypto.decrypt_cached(text)
    except Exception:
        return text


def _rows(project: KapProject, sql: str, params: Iterable[Any] = ()) -> list[tuple]:
    return [tuple(row) for row in project.connection.execute(sql, tuple(params))]


def cluster_snapshot(project: KapProject) -> dict[str, Any]:
    """Return cluster membership keyed by the decrypted cluster name."""
    names = {int(row[0]): _decrypt(row[1]) for row in _rows(project, "SELECT Id, Name FROM Clusters")}
    phrases: dict[int, list[str]] = defaultdict(list)
    phrase_cluster: dict[str, str] = {}
    for phrase_id, token, cluster in _rows(project, "SELECT Id, Phrase, Cluster FROM Phrases"):
        text = _decrypt(token)
        cluster_name = names.get(int(cluster), f"<missing:{cluster}>")
        phrase_cluster[text] = cluster_name
        if int(cluster) != -1:
            phrases[int(cluster)].append(text)
    clusters = []
    for cluster_id, name in names.items():
        if cluster_id == -1:
            continue
        members = sorted(phrases.get(cluster_id, []))
        row = _rows(
            project,
            "SELECT StrongClustering, Visible, ParentID, SortOrder, Disabled FROM Clusters WHERE Id = ?",
            (cluster_id,),
        )
        strength, visible, parent, sort_order, disabled = row[0] if row else (0, 0, 0, 0, 0)
        clusters.append(
            {
                "name": name,
                "members": members,
                "size": len(members),
                "strength": int(strength),
                "visible": int(visible),
                "parent": int(parent),
                "sort_order": int(sort_order),
                "disabled": int(disabled),
            }
        )
    sentinel_row = _rows(project, "SELECT Name FROM Clusters WHERE Id = -1")
    if sentinel_row:
        sentinel_name = _decrypt(sentinel_row[0][0])
    else:
        sentinel_name = "НЕ СГРУППИРОВАНО"
    sentinel = sorted(
        text for text, cluster in phrase_cluster.items() if cluster == sentinel_name
    )
    return {
        "clusters": sorted(clusters, key=lambda item: (item["name"], item["size"])),
        "phrase_cluster": phrase_cluster,
        "sentinel": sentinel,
        "sentinel_name": sentinel_name,
        "strength_histogram": dict(Counter(item["strength"] for item in clusters)),
        "visible_count": sum(1 for item in clusters if item["visible"]),
    }


def group_snapshot(project: KapProject) -> dict[str, Any]:
    """Return the right-pane tree as ``{path: sorted phrase texts}``."""
    rows = _rows(project, "SELECT id, parentID, isGroup, NameGroup, Phrase FROM ResTable")
    groups: dict[int, dict[str, Any]] = {}
    phrases: dict[int, list[str]] = defaultdict(list)
    for row_id, parent, is_group, name, phrase in rows:
        if int(is_group):
            groups[int(row_id)] = {
                "id": int(row_id),
                "parent": int(parent),
                "name": _decrypt(name),
            }
        else:
            phrases[int(parent)].append(_decrypt(phrase))

    def path_of(group_id: int) -> str:
        parts: list[str] = []
        seen: set[int] = set()
        current = group_id
        while current and current in groups and current not in seen:
            seen.add(current)
            parts.append(groups[current]["name"])
            current = groups[current]["parent"]
        return " / ".join(reversed(parts))

    tree: dict[str, list[str]] = {}
    for group_id in groups:
        tree[path_of(group_id)] = sorted(phrases.get(group_id, []))
    return {"groups": tree}


def phrase_snapshot(project: KapProject) -> dict[str, Any]:
    rows = _rows(
        project,
        "SELECT p.Id, p.Phrase, p.Cluster, v.P_N1, v.P_S1, v.P_S2, v.P_S3, v.P_S4 "
        "FROM Phrases p LEFT JOIN ParValueImp v ON v.ID = p.Id",
    )
    names = {int(row[0]): _decrypt(row[1]) for row in _rows(project, "SELECT Id, Name FROM Clusters")}
    items = {}
    for phrase_id, token, cluster, n1, s1, s2, s3, s4 in rows:
        text = _decrypt(token)
        items[text] = {
            "cluster": names.get(int(cluster), str(cluster)),
            "volume": n1,
            "p_s1": s1,
            "p_s2": s2,
            "p_s3": s3,
            "p_s4": s4,
        }
    return {"phrases": items}


def stopword_snapshot(project: KapProject) -> dict[str, Any]:
    tabs = {int(row[0]): _decrypt(row[1]) for row in _rows(project, "SELECT id, Name FROM StopWordsTab")}
    words: dict[str, list[str]] = defaultdict(list)
    for tab_id, name in _rows(project, "SELECT TabId, Name FROM StopWords"):
        words[tabs.get(int(tab_id), str(tab_id))].append(_decrypt(name))
    return {"stop_words": {tab: sorted(values) for tab, values in words.items()}}


SNAPSHOTS = {
    "clusters": cluster_snapshot,
    "groups": group_snapshot,
    "phrases": phrase_snapshot,
    "stopwords": stopword_snapshot,
}


def _membership_key(cluster: dict[str, Any]) -> tuple[str, ...]:
    return tuple(cluster["members"])


def diff_clusters(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    left_by_members = defaultdict(list)
    right_by_members = defaultdict(list)
    for cluster in left["clusters"]:
        left_by_members[_membership_key(cluster)].append(cluster)
    for cluster in right["clusters"]:
        right_by_members[_membership_key(cluster)].append(cluster)
    only_left = [key for key in left_by_members if key not in right_by_members]
    only_right = [key for key in right_by_members if key not in left_by_members]
    renamed = []
    for key in left_by_members.keys() & right_by_members.keys():
        lnames = sorted(item["name"] for item in left_by_members[key])
        rnames = sorted(item["name"] for item in right_by_members[key])
        if lnames != rnames:
            renamed.append({"members": list(key), "left_names": lnames, "right_names": rnames})
    strength_diff = []
    for key in left_by_members.keys() & right_by_members.keys():
        lstrengths = sorted(item["strength"] for item in left_by_members[key])
        rstrengths = sorted(item["strength"] for item in right_by_members[key])
        if lstrengths != rstrengths:
            strength_diff.append({"members": list(key), "left": lstrengths, "right": rstrengths})
    phrase_diffs = [
        {"phrase": phrase, "left": left["phrase_cluster"].get(phrase), "right": right["phrase_cluster"].get(phrase)}
        for phrase in left["phrase_cluster"].keys() | right["phrase_cluster"].keys()
        if left["phrase_cluster"].get(phrase) != right["phrase_cluster"].get(phrase)
    ]
    return {
        "left_clusters": len(left["clusters"]),
        "right_clusters": len(right["clusters"]),
        "left_sentinel": len(left["sentinel"]),
        "right_sentinel": len(right["sentinel"]),
        "left_strength": left["strength_histogram"],
        "right_strength": right["strength_histogram"],
        "only_left": [list(key) for key in only_left[:50]],
        "only_right": [list(key) for key in only_right[:50]],
        "renamed": renamed[:50],
        "strength_diff": strength_diff[:50],
        "phrase_diffs": phrase_diffs[:100],
        "phrase_diff_count": len(phrase_diffs),
        "only_left_count": len(only_left),
        "only_right_count": len(only_right),
        "renamed_count": len(renamed),
        "strength_diff_count": len(strength_diff),
    }


def diff_groups(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    left_groups = left["groups"]
    right_groups = right["groups"]
    only_left = sorted(set(left_groups) - set(right_groups))
    only_right = sorted(set(right_groups) - set(left_groups))
    changed = [
        {"path": path, "left_count": len(left_groups[path]), "right_count": len(right_groups[path])}
        for path in sorted(set(left_groups) & set(right_groups))
        if left_groups[path] != right_groups[path]
    ]
    return {
        "left_groups": len(left_groups),
        "right_groups": len(right_groups),
        "only_left": only_left[:50],
        "only_right": only_right[:50],
        "changed": changed[:50],
        "only_left_count": len(only_left),
        "only_right_count": len(only_right),
        "changed_count": len(changed),
    }


def diff_phrases(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    left_phrases = left["phrases"]
    right_phrases = right["phrases"]
    only_left = sorted(set(left_phrases) - set(right_phrases))
    only_right = sorted(set(right_phrases) - set(left_phrases))
    changed = [
        {"phrase": phrase, "left": left_phrases[phrase], "right": right_phrases[phrase]}
        for phrase in sorted(set(left_phrases) & set(right_phrases))
        if left_phrases[phrase] != right_phrases[phrase]
    ]
    return {
        "left_phrases": len(left_phrases),
        "right_phrases": len(right_phrases),
        "only_left": only_left[:50],
        "only_right": only_right[:50],
        "changed": changed[:50],
        "only_left_count": len(only_left),
        "only_right_count": len(only_right),
        "changed_count": len(changed),
    }


def diff_stopwords(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    left_words = left["stop_words"]
    right_words = right["stop_words"]
    return {
        "left_tabs": sorted(left_words),
        "right_tabs": sorted(right_words),
        "tabs_equal": left_words == right_words,
        "left": left_words,
        "right": right_words,
    }


DIFFS = {
    "clusters": diff_clusters,
    "groups": diff_groups,
    "phrases": diff_phrases,
    "stopwords": diff_stopwords,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("oracle", type=Path)
    parser.add_argument("ours", type=Path)
    parser.add_argument("--what", choices=[*SNAPSHOTS, "all"], default="all")
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args()

    names = list(SNAPSHOTS) if args.what == "all" else [args.what]
    try:
        with KapProject(str(args.oracle), readonly=True) as oracle:
            left = {name: SNAPSHOTS[name](oracle) for name in names}
        with KapProject(str(args.ours), readonly=True) as ours:
            right = {name: SNAPSHOTS[name](ours) for name in names}
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        return 2

    report = {name: DIFFS[name](left[name], right[name]) for name in names}
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for name in names:
        print(f"== {name} ==")
        print(json.dumps(report[name], ensure_ascii=False, indent=2)[:12000])
    different = any(
        report[name].get("phrase_diff_count")
        or report[name].get("only_left_count")
        or report[name].get("only_right_count")
        or report[name].get("changed_count")
        or report[name].get("renamed_count")
        or report[name].get("strength_diff_count")
        or report[name].get("tabs_equal") is False
        for name in names
    )
    return 1 if different else 0


if __name__ == "__main__":
    raise SystemExit(main())
