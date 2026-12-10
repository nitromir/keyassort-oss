"""Expand grouped dispositions into compact snapshot rows."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any


def expand_groups(
    response: Any,
    batch: list[dict[str, Any]],
    units: Mapping[int, Collection[int]],
    sections: list[dict[str, Any]],
    disputed: Collection[int] = (),
) -> tuple[list[dict[str, Any]], list[int]]:
    """Expand a row batch; return compact items and missing unit IDs in batch order.

    The batch is in snapshot order and units map local integer IDs to row IDs.
    A missing unit is ordered by its first batch member. Invalid input raises
    ValueError without returning partial items. Pass items to accept_rows for
    full identity validation; cluster-only scopes use their separate contract.
    """
    if not isinstance(response, dict) or set(response) != {"groups"}:
        raise ValueError("grouped response must contain only groups")
    groups = response["groups"]
    if not isinstance(groups, list) or not groups:
        raise ValueError("empty grouped response")
    if not batch or not isinstance(units, Mapping) or not units:
        raise ValueError("empty row batch or units")
    batch_ids = []
    for row in batch:
        if not isinstance(row, dict) or type(row.get("rowId")) is not int:
            raise ValueError("invalid batch row ID")
        batch_ids.append(row["rowId"])
    if len(set(batch_ids)) != len(batch_ids):
        raise ValueError("duplicate batch row ID")
    row_units = {}
    for number, rows in units.items():
        if (
            type(number) is not int
            or not isinstance(rows, Collection)
            or isinstance(rows, (str, bytes, Mapping))
            or not rows
        ):
            raise ValueError("invalid unit")
        for row_id in rows:
            if type(row_id) is not int or row_id in row_units:
                raise ValueError("invalid or duplicate unit row ID")
            row_units[row_id] = number
    if set(row_units) != set(batch_ids):
        raise ValueError("units must cover exactly the batch rows")
    if (
        not isinstance(disputed, Collection)
        or isinstance(disputed, (str, bytes, Mapping))
        or any(type(number) is not int for number in disputed)
    ):
        raise ValueError("invalid disputed unit number")
    disputed_ids = set(disputed)
    allowed = {"excluded"} | {
        f"section:{section['sectionId']}"
        for section in sections
        if isinstance(section, dict)
        and isinstance(section.get("sectionId"), str)
        and section["sectionId"].strip()
    }
    assignments = {}
    for group in groups:
        if (
            not isinstance(group, dict)
            or not {"to", "ids"} <= group.keys() <= {"to", "ids", "reason"}
            or not isinstance(group["to"], str)
            or not isinstance(group["ids"], list)
            or not group["ids"]
            or not isinstance(group.get("reason", ""), str)
        ):
            raise ValueError("invalid group")
        target, reason = group["to"], group.get("reason", "")
        if target not in allowed:
            raise ValueError("unknown disposition")
        for number in group["ids"]:
            if type(number) is not int or number not in units or number in assignments:
                raise ValueError("foreign or repeated unit number")
            if (target == "excluded" or number in disputed_ids) and not reason.strip():
                raise ValueError("missing reason")
            assignments[number] = (target, reason)
    items = []
    missing: dict[int, None] = {}
    for row in batch:
        row_id = row["rowId"]
        number = row_units[row_id]
        if number in assignments:
            target, reason = assignments[number]
            items.append({"rowId": row_id, "disposition": target, "reason": reason})
        else:
            missing[number] = None
    return items, list(missing)
