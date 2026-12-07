"""URL-overlap clustering for KeyAssort projects.

Implements the three algorithms documented for KeyAssort 3.2.5
(``docs/audit/website-features.md`` §3, CLU-01..CLU-19) on top of the
``SprUrls``/``UrlsAll`` tables:

``soft``
    Transitive connectivity.  If A shares the required URL set with B and B
    with C, then A and C join the same group even when they share nothing
    directly.  This is a connected-components computation over the
    overlap graph.
``middle``
    One central phrase per group.  A phrase joins when it shares at least
    ``strength`` URLs with that central phrase.  The original KeyAssort 3.2.5
    seeds the central phrases in ascending phrase id and claims every
    still-unassigned phrase at the threshold.  Singleton seeds stay in the
    intermediate list because they are valid migration targets; the run drops
    them only after migration.  See ``docs/behavior/clustering.md`` §5.2 for
    the oracle evidence.
``hard``
    Common intersection.  A phrase joins only while the intersection of every
    member's URL set stays at or above ``strength``.  The original KeyAssort
    3.2.5 rejects pairwise-3 groups whose common core is 2, so this is not a
    pairwise clique (``docs/behavior/clustering.md`` §5.3).

Data model
----------
Overlap is measured on ``SprUrls.id_url`` values, exactly like the reference
engine's ``HashSet<int>`` URL ids.  Only rows with a positive ``id_url`` and
a non-empty ``UrlsAll.url`` participate.  ``Disabled`` rows are always
ignored.  ``top_n`` keeps the first N rows per phrase after exclusion filters,
ordered by SERP position (``npp``).

Exclusions
----------
``exclusions`` accepts these entries:

* ``"@yandex-services"`` - hosts with a ``yandex`` label plus ``ya.ru`` and
  ``*.ya.ru`` (CLU-10, ``notYandexServ``).
* ``"@main-pages"`` - URLs whose path is empty or ``"/"`` (CLU-10,
  ``notMainPage``).
* ``"@list-urls"`` - URL ids pinned in ``ListUrls`` (CLU-10, ``prListUrls``).
* ``"@nps"``, ``"@spectr"``, ``"@new-results"`` - rows with the corresponding
  ``SprUrls`` flag set.  The flags' exact meaning is inferred from their
  column names; see ``docs/kap-format.md`` §4.6.
* ``"https://site.ru/page"`` - exact URL (trailing slash ignored).
* ``"site.ru"`` - the host and all of its subdomains.
* ``"site.ru/shop"`` - the host, its subdomains, and the ``/shop`` section.

The special tokens mirror the ``ClusteringQuery.not*Where`` SQL fragments
listed in ``docs/dotnet-api.md`` §4.2.

Migration (CLU-04)
------------------
With ``migration=True`` the engine uses the oracle's stronger-partner rules.
Middle moves a member to another existing group top when its overlap with that
top is strictly stronger than its overlap with the current top.  Hard selects
each next member by the largest intersection with the group's current common
URL set, with the lowest phrase id as the tie-break; that greedy max-common
partition reproduces the real 13,889-phrase Hard run exactly.  Ties keep the
current group, tops never move, and a group that loses all members is dropped.
``soft`` mode ignores migration because connected components already represent
the maximal transitive grouping.

Markers (CLU-06)
----------------
Marker phrase ids are processed as seeds before ordinary phrases and are
preferred as group tops.  In ``middle``/``hard`` mode a marker is never
absorbed as a member of another marker's group.  In ``soft`` mode markers
only influence the top of a component; a component is not split by markers
because that would break the documented transitive semantics.

Caps
----
Candidate pairs are generated from an inverted index (``url -> phrase ids``),
never from an all-pairs loop.  Two caps keep pathological SERPs bounded:

* ``MAX_POSTINGS_PER_URL`` (500): URLs that appear for more than 500 selected
  phrases are skipped.  They are usually catalogues or aggregators and would
  otherwise dominate the quadratic expansion.
* ``MAX_CANDIDATE_PAIRS`` (2000000): once the generated pair budget is spent,
  the remaining posting lists are ignored.  ``last_stats["truncated"]``
  reports it.  The reference project needs about 1.0M pairs; the budget is a
  class attribute so callers can raise or lower it.

Divergence from the reference (calibration pending)
---------------------------------------------------
The original bodies are IL-protected (``docs/audit/approach.md`` §1.3), so
this is a specification implementation, not a port.  The write policy
(visible scope, additive clusters, ``SortOrder=0``, sentinel, encrypted top
phrase) is oracle-verified.  The oracle keeps emptied cluster rows
(``Disabled = 1``), so :func:`apply_clusters` deletes them only with the
explicit ``prune=True`` opt-in.  Middle follows the original's id-order star
partition with singleton seeds retained as migration targets: on the full
13,889-phrase clean fixture it reproduces 2,149 of 2,156 oracle clusters
exactly (Jaccard 0.9987), and on the 300-phrase fixture 40 of 40.  The six
residual groups are dense beauty/photography niches where the oracle's tie
order is still unproven.  Known risks:

* The full 13,889-phrase fixture leaves six dense-niche groups where the
  oracle's tie order differs; every other oracle cluster is reproduced
  exactly.  ``docs/behavior/clustering.md`` §5.2 records the counts.
* ``hard`` uses the common-intersection rule, verified on the designed
  fixture (pairwise 3-overlaps with a 2-URL core are rejected).  On the real
  13,889-phrase project at strength 2 / TOP 20, the no-migration run matches
  all 229 oracle groups exactly, and the migration run (greedy max-common)
  matches all 230 oracle groups exactly.
* CLU-17 (synonyms, transliteration, close spellings) is not implemented.
  Clustering is pure URL overlap.
* ``soft`` was not run against the oracle in the current wave.
* ``SearchSystem`` is not part of the reference method signature available to
  us.  Oracle evidence (``docs/behavior/clustering.md`` §5 item 5) shows that
  a run uses exactly one engine (``ParamsClast.SearchSystem``).
  ``engine=None`` is kept as an explicit extension that unions both engines;
  production callers pass :data:`DEFAULT_ENGINE` or the user's active engine.
* The mapping between ``Clusters.StrongClustering`` (observed 2..3) and the
  numeric ``strength`` is not confirmed.  ``RECOMMENDED_STRENGTH`` follows the
  vendor's published clean values (hard 2, middle 3, soft 4).
* ``@main-pages`` recognises only empty and ``/`` paths.  A site whose home
  page is ``/index.html`` is not excluded unless that URL is passed as an
  exact exclusion.

``tests/fixtures/golden/clustering/*.json`` records the expected assignments
derived from this specification.  They are not yet calibrated against a run
of the original application.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterator
from urllib.parse import urlsplit

from . import crypto, db

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .kap import KapProject

__all__ = [
    "DEFAULT_ENGINE",
    "ClusterEngine",
    "ClusterResult",
    "apply_clusters",
]

#: Engine a production clustering run uses unless the caller passes one.
#: The oracle binds a run to the single active engine (``ParamsClast.SearchSystem``).
DEFAULT_ENGINE = "google"

_MODES = ("soft", "middle", "hard")
_IN_CHUNK = 500
_FULL_SCAN_THRESHOLD = 2000
_EXCLUSION_TOKENS = frozenset(
    {
        "@yandex-services",
        "@main-pages",
        "@list-urls",
        "@nps",
        "@spectr",
        "@new-results",
        "@disabled",
    }
)


def _pair_key(left: int, right: int) -> tuple[int, int]:
    return (left, right) if left < right else (right, left)


def _chunks(values: Sequence[int], size: int) -> Iterator[Sequence[int]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def _is_yandex_service(host: str) -> bool:
    labels = host.split(".")
    return host == "ya.ru" or host.endswith(".ya.ru") or "yandex" in labels


def _host_matches(host: str, rule_host: str) -> bool:
    return host == rule_host or host.endswith("." + rule_host)


def _path_matches(path: str, rule_path: str) -> bool:
    if not rule_path:
        return True
    return path == rule_path or path.startswith(rule_path + "/")


def _engine_code(engine: str | int | None) -> int | None:
    """Translate a search-system selector to the ``SprUrls`` value."""
    if engine is None:
        return None
    if isinstance(engine, int):
        if engine in (1, 2):
            return engine
        raise ValueError(
            f"unknown engine {engine!r}; expected 1, 2, 'yandex' or 'google'"
        )
    value = str(engine).strip().lower()
    if value in {"yandex", "yandex_xml", "xml", "1"}:
        return 1
    if value in {"google", "2"}:
        return 2
    raise ValueError(f"unknown engine {engine!r}; expected 1, 2, 'yandex' or 'google'")


def _validate_mode(mode: str) -> str:
    value = str(mode).strip().lower()
    if value not in _MODES:
        raise ValueError(f"unknown clustering mode {mode!r}; expected one of {_MODES}")
    return value


def _validate_strength(strength: int) -> int:
    try:
        value = int(strength)
    except (TypeError, ValueError):
        raise ValueError(f"strength must be an integer, got {strength!r}") from None
    if value < 1:
        raise ValueError("strength must be at least 1")
    return value


def _validate_top_n(top_n: int) -> int:
    try:
        value = int(top_n)
    except (TypeError, ValueError):
        raise ValueError(f"top_n must be an integer, got {top_n!r}") from None
    if value < 1:
        raise ValueError("top_n must be at least 1")
    return value


@dataclass(slots=True)
class ClusterResult:
    """One group produced by :meth:`ClusterEngine.cluster`.

    Attributes:
        mode: Clustering mode (``"soft"``, ``"middle"`` or ``"hard"``).
        phrase_ids: Sorted phrase ids in the group.
        top_phrase: Phrase id used as the group top / central phrase.
        strength: Minimum shared-URL count applied (KeyAssort's «сила»).
        evidence: For every non-top member, the sorted ``UrlsAll.id`` values
            that justify its membership (shared with the top, or with the
            spanning-tree parent in ``soft`` mode).
        max_shared: Strongest pairwise overlap observed inside the group.
    """

    mode: str
    phrase_ids: list[int]
    top_phrase: int
    strength: int
    evidence: dict[int, list[int]] = field(default_factory=dict)
    max_shared: int = 0
    site_url_id: int = -1

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "mode": self.mode,
            "phrase_ids": list(self.phrase_ids),
            "top_phrase": self.top_phrase,
            "strength": self.strength,
            "max_shared": self.max_shared,
            "site_url_id": self.site_url_id,
            "evidence": {
                str(phrase_id): list(url_ids)
                for phrase_id, url_ids in sorted(self.evidence.items())
            },
        }


@dataclass(slots=True)
class _Group:
    """Mutable group used during clustering and migration."""

    members: list[int]
    top: int
    links: dict[int, int] = field(default_factory=dict)


class _DisjointSet:
    """Union-find with path compression, used by ``soft`` mode."""

    def __init__(self) -> None:
        self.parent: dict[int, int] = {}

    def find(self, value: int) -> int:
        parent = self.parent.setdefault(value, value)
        while parent != self.parent[parent]:
            self.parent[parent] = self.parent[self.parent[parent]]
            parent = self.parent[parent]
        return parent

    def union(self, left: int, right: int) -> None:
        root_left = self.find(left)
        root_right = self.find(right)
        if root_left != root_right:
            self.parent[root_right] = root_left


class ClusterEngine:
    """Cluster phrases by shared SERP URLs.

    Args:
        project: An open :class:`keyassort.kap.KapProject` (or any object with
            a compatible ``connection`` attribute).  The engine only reads.

    Example:
        >>> engine = ClusterEngine(project)  # doctest: +SKIP
        >>> groups = engine.cluster([1, 2, 3], mode="middle", strength=3)
        >>> groups[0].top_phrase
        1
    """

    #: Recommended clean values from the vendor manual (CLU-05).
    RECOMMENDED_STRENGTH = {"hard": 2, "middle": 3, "soft": 4}

    #: Skip a URL that occurs for more than this many selected phrases.
    MAX_POSTINGS_PER_URL = 500
    #: Stop pair generation after this many pair updates.  The reference
    #: project (13.9k phrases) needs about 1.0M pairs; 2M keeps it untruncated
    #: at roughly 200-400 MB of counters.  Override the class attribute to
    #: trade memory for recall on larger cores.
    MAX_CANDIDATE_PAIRS = 2_000_000

    def __init__(self, project: "KapProject") -> None:
        self.project = project
        self.last_stats: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def cluster(
        self,
        phrase_ids: Iterable[int],
        mode: str = "middle",
        strength: int = 3,
        migration: bool = True,
        markers: set[int] | None = None,
        top_n: int = 10,
        exclusions: set[str] | None = None,
        *,
        engine: str | int | None = None,
    ) -> list[ClusterResult]:
        """Cluster ``phrase_ids`` by SERP URL overlap.

        Args:
            phrase_ids: Phrases to cluster.  Duplicates are ignored.
            mode: ``"soft"``, ``"middle"`` or ``"hard"``.
            strength: Minimum number of shared URLs (KeyAssort «сила»).
            migration: Move phrases to strictly stronger groups after the
                initial assignment (ignored in ``soft`` mode).
            markers: Phrase ids that must become cluster tops/seeds (CLU-06).
            top_n: Only the first N URLs per phrase take part (CLU-09).
            exclusions: URL exclusion rules; see the module docstring.
            engine: ``SearchSystem`` filter (1/``"yandex"`` or 2/``"google"``).
                ``None`` is an explicit extension that unions both engines;
                the oracle always clusters one engine.

        Returns:
            Groups ordered by size (descending) and top phrase id.  Phrases
            that found no qualifying link are absent; the caller places them
            in the «НЕ СГРУППИРОВАНО» bucket (CLU-16).

        Raises:
            ValueError: For an unknown mode, strength/top_n below 1, or an
                unknown exclusion token.
        """
        mode = _validate_mode(mode)
        strength = _validate_strength(strength)
        top_n = _validate_top_n(top_n)
        engine_code = _engine_code(engine)

        ids = sorted({int(phrase_id) for phrase_id in phrase_ids})
        self.last_stats = {
            "phrases_requested": len(ids),
            "phrases_with_urls": 0,
            "urls_indexed": 0,
            "candidate_pairs": 0,
            "pairs_at_strength": 0,
            "skipped_postings": 0,
            "truncated": False,
            "groups": 0,
            "unassigned": 0,
        }
        if not ids:
            return []

        marker_ids: set[int] = set()
        if markers:
            marker_ids = {int(marker) for marker in markers} & set(ids)
        self.last_stats["markers_used"] = len(marker_ids)

        rules, list_urls = self._parse_exclusions(exclusions)
        url_sets = self._load_url_sets(ids, top_n, rules, list_urls, engine_code)
        self.last_stats["phrases_with_urls"] = len(url_sets)
        if not url_sets:
            self.last_stats["unassigned"] = len(ids)
            return []

        pairs = self._pair_counts(url_sets)
        weights, adjacency = self._edges_at_strength(pairs, strength)
        self.last_stats["pairs_at_strength"] = len(weights)

        if mode == "soft":
            groups = self._soft_groups(ids, weights, adjacency, marker_ids)
        elif mode == "middle":
            groups = self._middle_groups(ids, adjacency, marker_ids)
        else:
            groups = self._hard_groups(
                ids,
                weights,
                adjacency,
                marker_ids,
                strength,
                url_sets,
                migration=migration,
            )

        if migration and mode == "middle" and groups:
            self._migrate(
                groups, weights, adjacency, mode, strength, marker_ids, url_sets
            )

        results = self._make_results(
            groups, mode, strength, url_sets, adjacency, marker_ids
        )
        assigned = sum(len(result.phrase_ids) for result in results)
        self.last_stats["groups"] = len(results)
        self.last_stats["unassigned"] = max(0, len(ids) - assigned)
        return results

    def cluster_by_site(
        self,
        phrase_ids: Iterable[int],
        site: str,
        *,
        strength: int = 3,
        top_n: int = 10,
        exclusions: set[str] | None = None,
        engine: str | int | None = None,
    ) -> list[ClusterResult]:
        """Group phrases by the page of ``site`` that ranks for them (CLU-07).

        This is the «Кластеризация по сайту» mode.  The vendor signature
        ``LoadForClusterizationSite(clusterID, ResultPhraseClaster,
        ResultClasterUrl)`` writes a phrase→cluster map plus a
        cluster→URL map, and ``StCluster.IdUrlSite`` stores that URL, so the
        observable algorithm is: for every phrase take the best-ranked URL
        that belongs to the target site and group phrases that share that
        URL.  The cluster top is the phrase with the best position for the
        page; ``site_url_id`` is written to ``Clusters.idUrlSite``.

        Phrases whose TOP-N URLs contain no page of the target site are
        unassigned.  Groups with fewer than two phrases are dropped, matching
        the other modes.

        Args:
            phrase_ids: Phrases to cluster.
            site: Target host (``example.com``) or URL prefix
                (``https://example.com/section``).  A bare host also matches
                its subdomains.
            strength: Recorded in ``StrongClustering``; site grouping itself
                does not need a shared-URL threshold.
            top_n: Only the first N URLs per phrase take part.
            exclusions: URL exclusion rules; see the module docstring.
            engine: ``SearchSystem`` filter; ``None`` unions both engines
                (explicit extension, not the oracle behavior).

        Returns:
            One :class:`ClusterResult` per site page with at least two
            phrases, each carrying ``site_url_id``.

        Note:
            The target-site source is inferred from the metadata: the vendor
            keeps it in ``Clustering.UrlSiteCluster`` but the settings dialog
            has no text field, so the reference likely takes it from the
            selected right-pane group.  Our caller passes the project's
            «Релевантная страница» value; see ``docs/behavior/clustering.md``.
        """
        target = (site or "").strip()
        if not target:
            raise ValueError("site must not be empty")
        if "://" not in target:
            target = "https://" + target
        parsed_site = urlsplit(target)
        site_host = (parsed_site.hostname or "").lower()
        if not site_host:
            raise ValueError(f"cannot parse site {site!r}")
        site_path = parsed_site.path if parsed_site.path not in ("", "/") else ""

        strength = _validate_strength(strength)
        top_n = _validate_top_n(top_n)
        engine_code = _engine_code(engine)
        ids = sorted({int(phrase_id) for phrase_id in phrase_ids})
        rules, list_urls = self._parse_exclusions(exclusions)
        url_sets = self._load_url_sets(ids, top_n, rules, list_urls, engine_code)

        def belongs(url: str) -> bool:
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
            if host != site_host and not host.endswith("." + site_host):
                return False
            return not site_path or parts.path.startswith(site_path)

        positions: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for row in self._serp_rows(ids, engine_code):
            phrase_id = int(row["pid"])
            url_id = int(row["url_id"])
            if url_id not in url_sets.get(phrase_id, ()):
                continue
            if not belongs(str(row["url"] or "")):
                continue
            positions[phrase_id].append((int(row["npp"] or 0), url_id))

        buckets: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for phrase_id, hits in positions.items():
            npp, url_id = min(hits)
            buckets[url_id].append((npp, phrase_id))

        results: list[ClusterResult] = []
        for url_id, members in sorted(buckets.items()):
            if len(members) < 2:
                continue
            members.sort()
            top_phrase = members[0][1]
            results.append(
                ClusterResult(
                    mode="site",
                    phrase_ids=sorted(phrase_id for _, phrase_id in members),
                    top_phrase=top_phrase,
                    strength=strength,
                    evidence={
                        phrase_id: [url_id]
                        for _, phrase_id in members
                        if phrase_id != top_phrase
                    },
                    max_shared=1,
                    site_url_id=url_id,
                )
            )
        self.last_stats = {
            "phrases_requested": len(ids),
            "phrases_with_urls": len(url_sets),
            "site_pages": len(buckets),
            "groups": len(results),
            "unassigned": len(ids) - sum(len(result.phrase_ids) for result in results),
        }
        return results

    def compare_tops(
        self,
        phrase_ids: Iterable[int],
        top_n: int = 10,
        *,
        engine: str | int | None = None,
    ) -> dict[str, Any]:
        """Return the SERP tops of ``phrase_ids`` and their pairwise overlaps.

        This backs the «Сравнить топы» dialog (CLU-13): 2 to 10 phrases,
        colour-coded overlap counts, optional TOP depth and search system.

        Args:
            phrase_ids: Phrases to compare.
            top_n: Number of SERP positions per phrase.
            engine: ``SearchSystem`` filter.  ``None`` keeps both engines;
                the oracle compare window shows both, so this is fine here.

        Returns:
            A dictionary with ``top_n``, ``phrases`` (id, decrypted text and
            ordered URLs), ``overlaps`` (one entry per pair, including zero
            counts) and ``missing`` (phrases without usable SERP rows).
        """
        top_n = _validate_top_n(top_n)
        engine_code = _engine_code(engine)
        ids = sorted({int(phrase_id) for phrase_id in phrase_ids})

        rows: dict[int, list[dict[str, Any]]] = {phrase_id: [] for phrase_id in ids}
        counted: dict[int, int] = {}
        for row in self._serp_rows(ids, engine_code):
            phrase_id = int(row["pid"])
            if counted.get(phrase_id, 0) >= top_n:
                continue
            url_id = int(row["url_id"])
            url = str(row["url"] or "")
            if url_id <= 0 or not url or int(row["disabled"] or 0):
                continue
            counted[phrase_id] = counted.get(phrase_id, 0) + 1
            rows[phrase_id].append(
                {"id": url_id, "url": url, "npp": int(row["npp"] or 0)}
            )

        texts = self._phrase_texts(ids)
        phrases = [
            {
                "phrase_id": phrase_id,
                "text": texts.get(phrase_id, ""),
                "urls": rows[phrase_id],
            }
            for phrase_id in ids
            if rows[phrase_id]
        ]
        missing = [phrase_id for phrase_id in ids if not rows[phrase_id]]

        url_sets = {
            phrase_id: {entry["id"] for entry in rows[phrase_id]} for phrase_id in ids
        }
        overlaps: list[dict[str, Any]] = []
        for index, left in enumerate(ids):
            for right in ids[index + 1 :]:
                shared = sorted(url_sets[left] & url_sets[right])
                overlaps.append(
                    {
                        "left": left,
                        "right": right,
                        "count": len(shared),
                        "url_ids": shared,
                    }
                )

        return {
            "top_n": top_n,
            "phrases": phrases,
            "overlaps": overlaps,
            "missing": missing,
        }

    def expand(
        self,
        phrase_ids: Iterable[int],
        existing_groups: Mapping[int, Iterable[int]],
        *,
        strength: int = 3,
        top_n: int = 10,
        exclusions: set[str] | None = None,
        engine: str | int | None = None,
    ) -> dict[str, Any]:
        """Attach new phrases to existing groups (CLU-08, semantic expansion).

        The intent of a group is represented by the union of its members'
        URL sets, mirroring the reference ``RightUrlsGroups`` structure
        (``IdUrl``/``IdGroup`` pairs, ``docs/dotnet-api.md`` §4.4).  A new
        phrase is assigned to the group with the largest overlap when that
        overlap reaches ``strength``; ties go to the lowest group id.

        Args:
            phrase_ids: New phrases to place.
            existing_groups: Mapping ``group_id -> phrase ids`` of the groups
                that already exist.
            strength: Minimum overlap with the group URL union.
            top_n: Only the first N URLs per phrase take part.
            exclusions: URL exclusion rules; see the module docstring.
            engine: ``SearchSystem`` filter; ``None`` unions both engines
                (explicit extension, not the oracle behavior).

        Returns:
            ``assignments`` (phrase id -> group id), ``unassigned``,
            ``matches`` (shared count and URL ids per assignment) and
            ``skipped`` (input phrases that already belong to a group).
        """
        strength = _validate_strength(strength)
        top_n = _validate_top_n(top_n)
        engine_code = _engine_code(engine)
        groups = self._normalize_groups(existing_groups)

        requested = sorted({int(phrase_id) for phrase_id in phrase_ids})
        existing_ids = {
            phrase_id for members in groups.values() for phrase_id in members
        }
        skipped = sorted(set(requested) & existing_ids)
        new_ids = [
            phrase_id for phrase_id in requested if phrase_id not in existing_ids
        ]

        all_ids = sorted(set(new_ids) | existing_ids)
        rules, list_urls = self._parse_exclusions(exclusions)
        url_sets = self._load_url_sets(all_ids, top_n, rules, list_urls, engine_code)

        unions: dict[int, set[int]] = {}
        for group_id, members in groups.items():
            merged: set[int] = set()
            for phrase_id in members:
                merged.update(url_sets.get(phrase_id, ()))
            unions[group_id] = merged

        assignments: dict[int, int] = {}
        matches: dict[int, dict[str, Any]] = {}
        unassigned: list[int] = []
        for phrase_id in new_ids:
            phrase_urls = url_sets.get(phrase_id, set())
            best_group: int | None = None
            best_shared: list[int] = []
            for group_id in sorted(groups):
                shared = sorted(phrase_urls & unions[group_id])
                if len(shared) < strength:
                    continue
                if (
                    best_group is None
                    or len(shared) > len(best_shared)
                    or (len(shared) == len(best_shared) and group_id < best_group)
                ):
                    best_group = group_id
                    best_shared = shared
            if best_group is None:
                unassigned.append(phrase_id)
                continue
            assignments[phrase_id] = best_group
            matches[phrase_id] = {
                "group_id": best_group,
                "shared": len(best_shared),
                "url_ids": best_shared,
            }

        return {
            "assignments": assignments,
            "unassigned": unassigned,
            "matches": matches,
            "skipped": skipped,
        }

    # ------------------------------------------------------------------
    # data loading
    # ------------------------------------------------------------------
    def _serp_rows(
        self, ids: Sequence[int], engine: int | None
    ) -> Iterator[sqlite3.Row]:
        """Yield ``SprUrls`` rows joined with ``UrlsAll`` for ``ids``."""
        conn = self.project.connection
        if not db.table_exists(conn, "SprUrls") or not db.table_exists(conn, "UrlsAll"):
            return
        select = (
            "SELECT s.id_phrase AS pid, s.npp AS npp, s.id_url AS url_id, "
            "s.nps AS nps, s.prSpectr AS prSpectr, s.prNewRes AS prNewRes, "
            "s.Disabled AS disabled, u.url AS url, u.host AS host, "
            "u.LocalPath AS local_path FROM SprUrls s "
            "JOIN UrlsAll u ON u.id = s.id_url"
        )
        order = " ORDER BY s.id_phrase, s.npp, s.id_url"
        if len(ids) <= _FULL_SCAN_THRESHOLD:
            for chunk in _chunks(ids, _IN_CHUNK):
                placeholders = ",".join("?" for _ in chunk)
                sql = f"{select} WHERE s.id_phrase IN ({placeholders})"
                params: list[Any] = list(chunk)
                if engine is not None:
                    sql += " AND s.SearchSystem = ?"
                    params.append(engine)
                yield from conn.execute(sql + order, params)
            return

        # Large selections: one table scan is cheaper than hundreds of IN lists.
        sql = select
        params = []
        if engine is not None:
            sql += " WHERE s.SearchSystem = ?"
            params.append(engine)
        wanted = set(ids)
        for row in conn.execute(sql + order, params):
            if int(row["pid"]) in wanted:
                yield row

    def _load_url_sets(
        self,
        ids: Sequence[int],
        top_n: int,
        rules: list[tuple[str, str, str]],
        list_urls: set[int],
        engine: int | None,
    ) -> dict[int, set[int]]:
        """Return ``phrase id -> set of URL ids`` after exclusions and TOP-N."""
        result: dict[int, set[int]] = {}
        counted: dict[int, int] = {}
        for row in self._serp_rows(ids, engine):
            phrase_id = int(row["pid"])
            if counted.get(phrase_id, 0) >= top_n:
                continue
            if self._is_excluded(row, rules, list_urls):
                continue
            url_id = int(row["url_id"])
            counted[phrase_id] = counted.get(phrase_id, 0) + 1
            result.setdefault(phrase_id, set()).add(url_id)
        return result

    def _phrase_texts(self, ids: Sequence[int]) -> dict[int, str]:
        conn = self.project.connection
        if not db.table_exists(conn, "Phrases"):
            return {}
        texts: dict[int, str] = {}
        for chunk in _chunks(ids, _IN_CHUNK):
            placeholders = ",".join("?" for _ in chunk)
            for row in conn.execute(
                f"SELECT Id, Phrase FROM Phrases WHERE Id IN ({placeholders})",
                list(chunk),
            ):
                texts[int(row["Id"])] = crypto.decrypt_cached(str(row["Phrase"] or ""))
        return texts

    # ------------------------------------------------------------------
    # exclusions
    # ------------------------------------------------------------------
    def _parse_exclusions(
        self, raw: set[str] | None
    ) -> tuple[list[tuple[str, str, str]], set[int]]:
        """Parse exclusion entries into ``(kind, host/url, path)`` rules."""
        # ponytail: our own string DSL mirrors the ClusteringQuery.not*Where
        # names; the reference exposes checkboxes.  Ceiling: no arbitrary
        # predicates.  Upgrade path: accept callables or a settings object.
        rules: list[tuple[str, str, str]] = []
        list_urls: set[int] = set()
        if not raw:
            return rules, list_urls
        for entry in sorted(
            {str(value).strip() for value in raw if str(value).strip()}
        ):
            if entry.startswith("@"):
                token = entry.lower()
                if token not in _EXCLUSION_TOKENS:
                    raise ValueError(
                        f"unknown exclusion token {entry!r}; expected one of "
                        f"{sorted(_EXCLUSION_TOKENS)}"
                    )
                if token == "@list-urls":
                    list_urls = self._read_list_urls()
                else:
                    rules.append((token, "", ""))
                continue
            if "://" in entry:
                rules.append(("@url", entry.rstrip("/"), ""))
                continue
            host, _, path = entry.partition("/")
            host = host.strip().lower()
            if not host:
                raise ValueError(f"invalid exclusion {entry!r}: empty host")
            clean_path = path.strip("/")
            rules.append(("@host", host, "/" + clean_path if clean_path else ""))
        return rules, list_urls

    def _read_list_urls(self) -> set[int]:
        conn = self.project.connection
        if not db.table_exists(conn, "ListUrls"):
            return set()
        try:
            return {int(row[0]) for row in conn.execute("SELECT id_url FROM ListUrls")}
        except sqlite3.Error:
            return set()

    def _is_excluded(
        self,
        row: sqlite3.Row,
        rules: list[tuple[str, str, str]],
        list_urls: set[int],
    ) -> bool:
        url_id = int(row["url_id"])
        if url_id <= 0 or int(row["disabled"] or 0):
            return True
        url = str(row["url"] or "")
        if not url:
            return True
        if url_id in list_urls:
            return True

        host = str(row["host"] or "").strip().lower()
        if not host:
            host = (urlsplit(url).hostname or "").lower()
        path = urlsplit(url).path
        if not path:
            local_path = str(row["local_path"] or "")
            path = local_path.split("?", 1)[0]

        for kind, value, rule_path in rules:
            if kind == "@yandex-services":
                if _is_yandex_service(host):
                    return True
            elif kind == "@main-pages":
                if path in ("", "/"):
                    return True
            elif kind == "@nps":
                if int(row["nps"] or 0):
                    return True
            elif kind == "@spectr":
                if int(row["prSpectr"] or 0):
                    return True
            elif kind == "@new-results":
                if int(row["prNewRes"] or 0):
                    return True
            elif kind == "@disabled":
                if int(row["disabled"] or 0):
                    return True
            elif kind == "@url":
                if url.rstrip("/") == value:
                    return True
            elif kind == "@host":
                if _host_matches(host, value) and _path_matches(path, rule_path):
                    return True
        return False

    # ------------------------------------------------------------------
    # pair generation
    # ------------------------------------------------------------------
    def _pair_counts(self, url_sets: dict[int, set[int]]) -> dict[tuple[int, int], int]:
        """Count shared URLs per candidate pair using an inverted index."""
        # ponytail: overlap identity is SprUrls.id_url only; there is no
        # synonym/transliteration stage (CLU-17).  Ceiling: clusters that only
        # a synonym bridge would join are missed.  Upgrade path: normalise
        # phrase tokens before loading, or add lemma-expanded URL keys.
        postings: dict[int, list[int]] = defaultdict(list)
        for phrase_id in sorted(url_sets):
            for url_id in sorted(url_sets[phrase_id]):
                postings[url_id].append(phrase_id)
        self.last_stats["urls_indexed"] = len(postings)

        pairs: dict[tuple[int, int], int] = {}
        for url_id in sorted(postings):
            phrase_list = postings[url_id]
            size = len(phrase_list)
            if size < 2:
                continue
            if size > self.MAX_POSTINGS_PER_URL:
                # ponytail: drop ubiquitous URLs instead of top-K pruning.
                # Ceiling: a real cluster whose only common URL is a huge
                # aggregator page is missed.  Upgrade path: keep the first K
                # positions per URL, or score with a sparse matrix.
                self.last_stats["skipped_postings"] += 1
                continue
            estimate = size * (size - 1) // 2
            if self.last_stats["candidate_pairs"] + estimate > self.MAX_CANDIDATE_PAIRS:
                # ponytail: hard budget stop at a posting-list boundary.
                # Ceiling: later URLs are ignored, so results depend on URL id
                # order.  Upgrade path: per-seed candidate pruning.
                self.last_stats["truncated"] = True
                break
            for index in range(size):
                left = phrase_list[index]
                for right in phrase_list[index + 1 :]:
                    key = _pair_key(left, right)
                    pairs[key] = pairs.get(key, 0) + 1
            self.last_stats["candidate_pairs"] += estimate
        return pairs

    def _edges_at_strength(
        self, pairs: dict[tuple[int, int], int], strength: int
    ) -> tuple[dict[tuple[int, int], int], dict[int, list[tuple[int, int]]]]:
        weights = {pair: count for pair, count in pairs.items() if count >= strength}
        adjacency: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for (left, right), count in weights.items():
            adjacency[left].append((count, right))
            adjacency[right].append((count, left))
        for phrase_id in adjacency:
            adjacency[phrase_id].sort(key=lambda item: (-item[0], item[1]))
        return weights, adjacency

    # ------------------------------------------------------------------
    # mode implementations
    # ------------------------------------------------------------------
    def _soft_groups(
        self,
        ids: Sequence[int],
        weights: dict[tuple[int, int], int],
        adjacency: dict[int, list[tuple[int, int]]],
        marker_ids: set[int],
    ) -> list[_Group]:
        components = _DisjointSet()
        for phrase_id in ids:
            components.find(phrase_id)
        for left, right in sorted(weights):
            components.union(left, right)

        buckets: dict[int, list[int]] = defaultdict(list)
        for phrase_id in ids:
            buckets[components.find(phrase_id)].append(phrase_id)

        groups: list[_Group] = []
        for members in buckets.values():
            if len(members) < 2:
                continue
            # Oracle evidence (docs/behavior/clustering.md §5.1): a Soft
            # component's top is its lowest phrase id; the marker setting is
            # off by default, so an explicit marker is the only override.
            marker_members = [member for member in members if member in marker_ids]
            top = min(marker_members) if marker_members else min(members)
            links = self._spanning_links(members, top, adjacency)
            groups.append(_Group(members=sorted(members), top=top, links=links))
        return groups

    def _middle_groups(
        self,
        ids: Sequence[int],
        adjacency: dict[int, list[tuple[int, int]]],
        marker_ids: set[int],
    ) -> list[_Group]:
        assigned: set[int] = set()
        groups: list[_Group] = []
        for seed in self._seed_order(ids, adjacency, marker_ids):
            if seed in assigned:
                continue
            members = [seed]
            for _, other in adjacency.get(seed, ()):
                if other in assigned:
                    continue
                if marker_ids and other in marker_ids:
                    continue
                members.append(other)
            assigned.update(members)
            # Oracle evidence (docs/behavior/clustering.md §5.2): singleton
            # seeds are kept here on purpose.  They are valid migration
            # targets; the run drops them only after migration, when they
            # still have no member.  Dropping them earlier loses the
            # strongest-partner promotion the oracle performs.
            groups.append(
                _Group(
                    members=sorted(members),
                    top=seed,
                    links={member: seed for member in members if member != seed},
                )
            )
        return groups

    def _hard_groups(
        self,
        ids: Sequence[int],
        weights: dict[tuple[int, int], int],
        adjacency: dict[int, list[tuple[int, int]]],
        marker_ids: set[int],
        strength: int,
        url_sets: dict[int, set[int]],
        *,
        migration: bool,
    ) -> list[_Group]:
        assigned: set[int] = set()
        groups: list[_Group] = []
        for seed in self._seed_order(ids, adjacency, marker_ids):
            if seed in assigned:
                continue
            members = [seed]
            # Oracle evidence (docs/behavior/clustering.md §5.3, fixture
            # "hi a/b/c"): Hard keeps the intersection of every member's URL
            # set at or above the strength.  Pairwise 3-overlaps with a
            # 2-URL common core are rejected, so this is NOT a clique.
            common = set(url_sets.get(seed, ()))
            if migration:
                # Oracle evidence (real 13,889-phrase project, Hard strength 2
                # TOP 20): migration chooses the phrase that keeps the largest
                # common URL set with the group, not the largest overlap with
                # the seed.  That greedy max-common rule reproduces all 230
                # oracle clusters exactly; the static id-order claim produces
                # the no-migration partition.
                while True:
                    best_id: int | None = None
                    best_score: tuple[int, int] | None = None
                    for _, other in adjacency.get(seed, ()):
                        if other in assigned or other in members:
                            continue
                        if marker_ids and other in marker_ids:
                            continue
                        candidate = common & url_sets.get(other, set())
                        if len(candidate) < strength:
                            continue
                        score = (len(candidate), -other)
                        if best_score is None or score > best_score:
                            best_id = other
                            best_score = score
                    if best_id is None:
                        break
                    members.append(best_id)
                    common &= url_sets.get(best_id, set())
            else:
                for _, other in sorted(
                    adjacency.get(seed, ()), key=lambda item: item[1]
                ):
                    if other in assigned:
                        continue
                    if marker_ids and other in marker_ids:
                        continue
                    candidate = common & url_sets.get(other, set())
                    if len(candidate) >= strength:
                        members.append(other)
                        common = candidate
            if len(members) < 2 and seed not in marker_ids:
                continue
            assigned.update(members)
            groups.append(
                _Group(
                    members=sorted(members),
                    top=seed,
                    links={member: seed for member in members if member != seed},
                )
            )
        return groups

    def _seed_order(
        self,
        ids: Sequence[int],
        adjacency: dict[int, list[tuple[int, int]]],
        marker_ids: set[int],
    ) -> list[int]:
        # Oracle evidence (docs/behavior/clustering.md): the cluster name is
        # the lowest phrase id in 82% of sampled clusters, and an id-order
        # star partition reproduces the oracle far better than degree order
        # (avg Jaccard 0.856 vs 0.79 for SortOrder).  Markers still win.
        markers = sorted(phrase_id for phrase_id in ids if phrase_id in marker_ids)
        return markers + [
            phrase_id for phrase_id in sorted(ids) if phrase_id not in marker_ids
        ]

    def _choose_top(
        self,
        members: Sequence[int],
        weights: dict[tuple[int, int], int],
        marker_ids: set[int],
    ) -> int:
        member_set = set(members)

        def score(phrase_id: int) -> tuple[int, int]:
            total = sum(
                weights.get(_pair_key(phrase_id, member), 0)
                for member in member_set
                if member != phrase_id
            )
            return (total, -phrase_id)

        candidates = [member for member in members if member in marker_ids] or list(
            members
        )
        return max(candidates, key=score)

    def _spanning_links(
        self,
        members: Sequence[int],
        top: int,
        adjacency: dict[int, list[tuple[int, int]]],
    ) -> dict[int, int]:
        member_set = set(members)
        links: dict[int, int] = {}
        seen = {top}
        queue: deque[int] = deque([top])
        while queue:
            current = queue.popleft()
            for _, other in adjacency.get(current, ()):
                if other in member_set and other not in seen:
                    seen.add(other)
                    links[other] = current
                    queue.append(other)
        return links

    # ------------------------------------------------------------------
    # migration
    # ------------------------------------------------------------------
    def _migrate(
        self,
        groups: list[_Group],
        weights: dict[tuple[int, int], int],
        adjacency: dict[int, list[tuple[int, int]]],
        mode: str,
        strength: int,
        marker_ids: set[int],
        url_sets: dict[int, set[int]],
    ) -> None:
        # Oracle evidence (docs/behavior/clustering.md §5.2, full clean
        # project): Middle migration only moves a member to an *existing*
        # group top with a strictly stronger link.  It never promotes a plain
        # member to a new top; singleton seeds from the base pass are already
        # in the list and serve as the promotion targets.  With that rule the
        # 13,889-phrase oracle fixture reproduces 2,149 of 2,156 clusters
        # exactly (Jaccard 0.9987).  Promoting arbitrary partners instead
        # over-merges and drops the match to Jaccard 0.75.
        # Hard migration is part of ``_hard_groups`` (greedy max-common); it
        # is not a post-pass.
        tops = {group.top for group in groups}
        assignment = {
            member: index
            for index, group in enumerate(groups)
            for member in group.members
        }
        for _ in range(3):
            group_by_top = {group.top: index for index, group in enumerate(groups)}
            moved = False
            for phrase_id in sorted(assignment):
                if phrase_id in tops:
                    continue
                current_index = assignment[phrase_id]
                current = groups[current_index]
                current_link = weights.get(_pair_key(phrase_id, current.top), 0)
                best_link = current_link
                best_top: int | None = None
                for count, other in adjacency.get(phrase_id, ()):
                    if other not in group_by_top:
                        continue
                    if count > best_link:
                        best_link = count
                        best_top = other
                if best_top is None:
                    continue
                target = groups[group_by_top[best_top]]
                if target is current:
                    continue
                current.members.remove(phrase_id)
                current.links.pop(phrase_id, None)
                target.members.append(phrase_id)
                target.members.sort()
                target.links[phrase_id] = target.top
                assignment[phrase_id] = group_by_top[target.top]
                moved = True

            groups[:] = [
                group
                for group in groups
                if len(group.members) >= 2 or group.top in marker_ids
            ]
            assignment = {
                member: index
                for index, group in enumerate(groups)
                for member in group.members
            }
            tops = {group.top for group in groups}
            if not moved:
                break

    # ------------------------------------------------------------------
    # result assembly
    # ------------------------------------------------------------------
    def _make_results(
        self,
        groups: list[_Group],
        mode: str,
        strength: int,
        url_sets: dict[int, set[int]],
        adjacency: dict[int, list[tuple[int, int]]],
        marker_ids: set[int],
    ) -> list[ClusterResult]:
        results: list[ClusterResult] = []
        for group in groups:
            if len(group.members) < 2 and group.top not in marker_ids:
                continue
            evidence: dict[int, list[int]] = {}
            for member in group.members:
                if member == group.top:
                    continue
                parent = group.links.get(member, group.top)
                evidence[member] = sorted(
                    url_sets.get(member, set()) & url_sets.get(parent, set())
                )
            member_set = set(group.members)
            max_shared = 0
            for member in group.members:
                for count, other in adjacency.get(member, ()):
                    if other in member_set and count > max_shared:
                        max_shared = count
            results.append(
                ClusterResult(
                    mode=mode,
                    phrase_ids=sorted(group.members),
                    top_phrase=group.top,
                    strength=strength,
                    evidence=evidence,
                    max_shared=max_shared,
                )
            )
        results.sort(key=lambda result: (-len(result.phrase_ids), result.top_phrase))
        return results

    @staticmethod
    def _normalize_groups(
        existing_groups: Mapping[int, Iterable[int]],
    ) -> dict[int, list[int]]:
        if not isinstance(existing_groups, Mapping):
            raise TypeError(
                "existing_groups must be a mapping of group id -> phrase ids"
            )
        result: dict[int, list[int]] = {}
        for group_id, members in existing_groups.items():
            result[int(group_id)] = sorted({int(member) for member in members})
        return result


def apply_clusters(
    project: "KapProject",
    results: Iterable[ClusterResult],
    *,
    replace: bool = True,
    visible_scope: bool = False,
    prune: bool = False,
) -> dict[str, int]:
    """Write clustering results into ``Clusters`` and ``Phrases.Cluster``.

    This is the database side of :meth:`ClusterEngine.cluster`.  The engine is
    pure; this function performs the single transaction that KeyAssort does
    after a clustering run:

    * the sentinel ``Clusters.Id = -1`` («НЕ СГРУППИРОВАНО») is ensured;
    * with ``replace=True`` all other clusters are marked ``Disabled = 1``
      (the rows stay in the table, matching the vendor) and every phrase is
      reset to ``Cluster = -1``;
    * one flat cluster row is inserted per result, with the encrypted top
      phrase in ``Name`` and the applied strength in ``StrongClustering``;
    * ``Phrases.Cluster`` is set for every member.

    ``ResTable`` (the right-pane structure) is never touched.

    Args:
        project: Open :class:`keyassort.kap.KapProject`.
        results: Results from :meth:`ClusterEngine.cluster`.
        replace: Replace the existing left tree.  ``False`` appends new
            clusters and only reassigns the phrases in ``results``.
        visible_scope: Match the original's partial-scope run.  Visible
            phrases are reset to the sentinel and new clusters are appended;
            old cluster rows are kept even when they become empty.  Oracle
            evidence: ``cluster-test.kap`` went from 564 to 784 cluster rows
            and 203 to 423 visible rows, which is exactly additive.  ``replace``
            is ignored when this flag is set.
        prune: Delete cluster rows that have no phrases after the run.  The
            vendor verified behavior is the opposite (it keeps the rows and
            only sets ``Disabled = 1``, ``docs/behavior/clustering.md`` §1.2
            and §5), so pruning is opt-in and off by default.  The sentinel is
            never deleted; phrases are never deleted and keep their
            ``SortOrder``.

    Returns:
        ``{"clusters": inserted, "phrases": assigned, "deleted": retired}``.
        ``deleted`` counts the previously active clusters that were disabled.
        With ``prune=True`` the dict also carries ``"pruned"`` — the number of
        empty cluster rows deleted.
    """
    if getattr(project, "readonly", False):
        raise db.KapError(f"{project.path.name} is opened read-only")
    conn = project.connection
    if not (db.table_exists(conn, "Clusters") and db.table_exists(conn, "Phrases")):
        raise db.KapError("project has no Clusters/Phrases tables")

    batch = list(results)
    deleted = 0
    assigned = 0
    inserted = 0
    with db.transaction(conn):
        sentinel = conn.execute("SELECT 1 FROM Clusters WHERE Id = -1").fetchone()
        if sentinel is None:
            conn.execute(
                "INSERT INTO Clusters (Id, ParentID, Name, Visible, BackColor, "
                "PhraseID, Disabled, idUrlSite, idTab, StrongClustering, SortOrder) "
                "VALUES (-1, 0, ?, 1, -1, 0, 0, -1, 1, 0, 1)",
                (crypto.encrypt("НЕ СГРУППИРОВАНО"),),
            )
        if visible_scope:
            # Oracle evidence: a partial-scope run is additive.  The visible
            # phrases are reset to the sentinel and new clusters are appended;
            # the old cluster rows stay in place even when they become empty
            # (cluster-test.kap: 564 -> 784 rows, 203 -> 423 visible).
            conn.execute("UPDATE Phrases SET Cluster = -1 WHERE Visible = 1")
        elif replace:
            # Oracle evidence (matrix.kap, repeated runs 2026-12-03): the
            # vendor does not delete old cluster rows.  It marks them
            # Disabled = 1 and clears their members; new clusters get the next
            # ids.  The rows stay in the table, so a later diff sees the
            # history instead of a shrinking table.
            deleted = int(
                conn.execute(
                    "SELECT count(*) FROM Clusters WHERE Id <> -1 AND Disabled = 0"
                ).fetchone()[0]
            )
            conn.execute("UPDATE Clusters SET Disabled = 1 WHERE Id <> -1")
            conn.execute("UPDATE Phrases SET Cluster = -1 WHERE Cluster <> -1")

        next_id = max(
            1,
            int(conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Clusters").fetchone()[0])
            + 1,
        )
        for result in batch:
            phrase_ids = sorted({int(phrase_id) for phrase_id in result.phrase_ids})
            if not phrase_ids:
                continue
            row = conn.execute(
                "SELECT Phrase FROM Phrases WHERE Id = ?", (int(result.top_phrase),)
            ).fetchone()
            if row is None:
                raise db.KapError(
                    f"cluster top phrase {result.top_phrase} is missing from Phrases"
                )
            name = crypto.encrypt(crypto.decrypt_text(row["Phrase"]))
            cluster_id = next_id
            next_id += 1
            conn.execute(
                "INSERT INTO Clusters (Id, ParentID, Name, Visible, BackColor, "
                "PhraseID, Disabled, idUrlSite, idTab, StrongClustering, SortOrder) "
                "VALUES (?, 0, ?, 1, -1, 0, 0, ?, 1, ?, ?)",
                # Oracle evidence: every cluster created by a run has
                # SortOrder=0; only the sentinel row has SortOrder=1.
                (cluster_id, name, int(result.site_url_id), int(result.strength), 0),
            )
            inserted += 1
            for chunk in _chunks(phrase_ids, _IN_CHUNK):
                marks = ",".join("?" * len(chunk))
                cursor = conn.execute(
                    f"UPDATE Phrases SET Cluster = ? WHERE Id IN ({marks})",
                    (cluster_id, *chunk),
                )
                assigned += int(cursor.rowcount or 0)
        stats = {"clusters": inserted, "phrases": assigned, "deleted": deleted}
        if prune:
            # Drop cluster rows that lost every phrase.  The sentinel and
            # parent rows with children stay; Phrases are untouched, so no
            # phrase and no phrase SortOrder is lost.
            parents = [
                int(row[0])
                for row in conn.execute(
                    "SELECT DISTINCT ParentID FROM Clusters WHERE ParentID <> 0"
                )
            ]
            sql = (
                "DELETE FROM Clusters WHERE Id <> -1 "
                "AND Id NOT IN (SELECT Cluster FROM Phrases WHERE Cluster <> -1)"
            )
            marks = ",".join("?" * len(parents))
            if parents:
                sql += f" AND Id NOT IN ({marks})"
            cursor = conn.execute(sql, parents)
            stats["pruned"] = int(cursor.rowcount or 0)
        return stats
