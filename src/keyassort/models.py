"""Data models returned by :class:`keyassort.kap.KapProject`.

The classes are plain dataclasses so they can be serialised to JSON by the CLI
and the web UI.  They never hold a database reference.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = ["Cluster", "Group", "Phrase", "ProjectInfo"]


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@dataclass(slots=True)
class Group:
    """A group (folder) node from ``ResTable`` or ``Clusters``.

    Attributes:
        id: Row id of the group.
        name: Decrypted group name.
        parent_id: Parent group id, ``0`` for top-level groups.
        sort_order: 1-based position among siblings.
        tab: ``"results"`` or ``"clusters"``.
        path: Human readable path such as ``"АНГЛИЙСКИЙ / agency"``.
        depth: Nesting level, ``0`` for top-level groups.
        phrase_count: Number of phrases directly inside this group.
        total_phrase_count: Number of phrases in the group subtree.
        child_count: Number of direct child groups.
        language: Detected or assigned language code, when known.
        back_color: KeyAssort colour value (``-1`` when unset).
        disabled: KeyAssort disabled flag.
        comment: Free-form comment stored in ``ResTable.Comment``.
        children: Direct child groups when the node comes from ``tree()``.
    """

    id: int
    name: str
    parent_id: int = 0
    sort_order: int = 0
    tab: str = "results"
    path: str = ""
    depth: int = 0
    phrase_count: int = 0
    total_phrase_count: int = 0
    child_count: int = 0
    language: str | None = None
    back_color: int = -1
    disabled: bool = False
    comment: str = ""
    children: list["Group"] = field(default_factory=list)

    def to_dict(self, include_children: bool = True) -> dict[str, Any]:
        """Return a JSON serialisable representation of the group."""
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "parent_id": self.parent_id,
            "sort_order": self.sort_order,
            "tab": self.tab,
            "path": self.path,
            "depth": self.depth,
            "phrase_count": self.phrase_count,
            "total_phrase_count": self.total_phrase_count,
            "child_count": self.child_count,
            "language": self.language,
            "back_color": self.back_color,
            "disabled": self.disabled,
            "comment": self.comment,
        }
        if include_children:
            data["children"] = [child.to_dict(include_children=True) for child in self.children]
        return data


@dataclass(slots=True)
class Phrase:
    """A phrase row from ``ResTable`` joined with its ``ParValueImp`` metadata.

    Attributes:
        row_id: ``ResTable.id`` of the phrase row (the handle used by
            :meth:`keyassort.kap.KapProject.delete_phrase` and
            :meth:`keyassort.kap.KapProject.move_phrase`).
        phrase_id: ``Phrases.Id`` referenced by ``ResTable.PhraseID``.
        text: Decrypted phrase text.
        group_id: Parent group id.
        sort_order: 0-based position inside the group.
        tab: Always ``"results"`` for phrases returned by ``phrases()``.
        language: ``ParValueImp.P_S3`` when present.
        volume: ``ParValueImp.P_N1`` when present.
        params: Raw ``ParValueImp`` string columns keyed by column name.
    """

    row_id: int
    phrase_id: int
    text: str
    group_id: int
    sort_order: int = 0
    tab: str = "results"
    language: str | None = None
    volume: float | None = None
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON serialisable representation of the phrase."""
        return {
            "row_id": self.row_id,
            "phrase_id": self.phrase_id,
            "text": self.text,
            "group_id": self.group_id,
            "sort_order": self.sort_order,
            "tab": self.tab,
            "language": self.language,
            "volume": self.volume,
            "params": dict(self.params),
        }


@dataclass(slots=True)
class Cluster:
    """A cluster node from ``Clusters``.

    Attributes:
        id: ``Clusters.Id`` (the root row uses ``-1``).
        name: Decrypted cluster name.
        parent_id: Parent cluster id, ``0`` for top-level clusters.
        sort_order: 1-based position among siblings.
        visible: ``Clusters.Visible`` flag.
        strong_clustering: ``Clusters.StrongClustering`` value.
        phrase_count: Number of ``Phrases`` rows pointing at this cluster.
        path: Human readable path.
        children: Direct child clusters when built by ``tree("clusters")``.
    """

    id: int
    name: str
    parent_id: int = 0
    sort_order: int = 0
    visible: bool = True
    strong_clustering: int = 0
    phrase_count: int = 0
    path: str = ""
    children: list["Cluster"] = field(default_factory=list)

    def to_dict(self, include_children: bool = True) -> dict[str, Any]:
        """Return a JSON serialisable representation of the cluster."""
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "parent_id": self.parent_id,
            "sort_order": self.sort_order,
            "visible": self.visible,
            "strong_clustering": self.strong_clustering,
            "phrase_count": self.phrase_count,
            "path": self.path,
        }
        if include_children:
            data["children"] = [child.to_dict(include_children=True) for child in self.children]
        return data


@dataclass(slots=True)
class ProjectInfo:
    """Summary of a ``.kap`` project.

    Attributes:
        path: Absolute path of the project file.
        name: File name of the project.
        size_bytes: Size of the project file.
        modified: Last modification time as an ISO-8601 string.
        readonly: Whether the project was opened read-only.
        version: ``Properties.VersionProjectDB`` when present.
        tabs: ``Tabs`` rows as dictionaries.
        counts: Row counts per logical entity.
        languages: Phrase counts per ``ParValueImp.P_S3`` language code.
        properties: Selected ``Properties`` rows as a dictionary.
    """

    path: str
    name: str
    size_bytes: int = 0
    modified: str = ""
    readonly: bool = False
    version: str = ""
    tabs: list[dict[str, Any]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    languages: dict[str, int] = field(default_factory=dict)
    properties: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON serialisable representation of the project info."""
        return {
            "path": self.path,
            "name": self.name,
            "size_bytes": self.size_bytes,
            "modified": self.modified,
            "readonly": self.readonly,
            "version": self.version,
            "tabs": [dict(tab) for tab in self.tabs],
            "counts": dict(self.counts),
            "languages": dict(self.languages),
            "properties": dict(self.properties),
        }
