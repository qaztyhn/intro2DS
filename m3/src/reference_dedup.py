"""Deterministic field-wise merging of already normalized reference rows.

All rows here come from the same selected M1 snapshot; the reference schema does
not carry a source authority or timestamp. For each field, copy its nonempty
value when there is no conflict. When values disagree, prefer the value from
the most complete *original* source row, breaking ties by canonical JSON of
that row. This tie-break makes no claim about which metadata is true. Every
conflicting value and the chosen value are retained in the warning for review
against the source snapshot. Author lists are atomic values, never unions.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import json

from .contracts import KEYS, SCHEMAS


_KEYS = KEYS["references"]
_FIELDS = tuple(name for name in SCHEMAS["references"].names if name not in _KEYS)


def _has_value(value):
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return any(_has_value(item) for item in value)
    return value is not None


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def merge_reference_rows(rows, *, logger):
    """Merge a complete group at once, without mutating or ordering by input rows.

    Callers normalize publication/reference IDs and validate value types before
    calling this helper. Missing strings/lists are represented uniformly by None.
    """
    groups = defaultdict(list)
    for row in rows:
        key = tuple(row[name] for name in _KEYS)
        values = {field: row.get(field) if _has_value(row.get(field)) else None
                  for field in _FIELDS}
        groups[key].append(values)

    merged = []
    for key, records in sorted(groups.items()):
        # Rank original records once: merging must not change a row's priority.
        records.sort(key=lambda row: (-sum(_has_value(row[field]) for field in _FIELDS),
                                      _canonical(row)))
        result = dict(zip(_KEYS, key))
        for field in _FIELDS:
            present = [row[field] for row in records if _has_value(row[field])]
            result[field] = deepcopy(present[0]) if present else None
            alternatives = {_canonical(value): value for value in present}
            if len(alternatives) > 1:
                logger.warning(
                    "[references] conflicting metadata %s field=%s values=%s chosen=%s "
                    "policy=original-row-completeness-then-canonical-json; review source snapshot",
                    key, field, _canonical([alternatives[k] for k in sorted(alternatives)]),
                    _canonical(result[field]),
                )
        merged.append(result)
    return merged
