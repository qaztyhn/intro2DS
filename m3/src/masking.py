"""Entry-level ID masking and disk-backed comparison of pair features."""
from contextlib import closing, contextmanager
from decimal import Decimal
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import pickle
import sqlite3
import tempfile

import pyarrow as pa
import pyarrow.parquet as pq

from .contracts import KEYS, MaskConfig

PAIR_KEYS = ", ".join(KEYS["pairs"])


def mask_fraction_name(fraction):
    """Stable decimal name shared by mask directories and experiment reports."""
    return format(Decimal(str(fraction)).normalize(), "f") if fraction else "0"


def validate_mask_config(mask):
    if mask is None:
        return
    if not isinstance(mask, MaskConfig):
        raise TypeError('mask must be contracts.MaskConfig or None')
    if not math.isfinite(mask.fraction) or not 0 <= mask.fraction <= 1:
        raise ValueError('mask.fraction must be within [0, 1]')
    if set(mask.fields) - {'url', 'doi', 'arxiv_id'}:
        raise ValueError('unsupported mask fields')


def is_masked(arxiv_id: str, citation_key: str, mask: MaskConfig | None) -> bool:
    if mask is None:
        return False
    validate_mask_config(mask)
    # JSON encoding avoids ambiguous concatenations of key components.
    payload = json.dumps([arxiv_id, citation_key, mask.seed], ensure_ascii=False,
                         separators=(',', ':')).encode('utf-8')
    value = int.from_bytes(hashlib.sha256(payload).digest()[:8], 'big')
    return value < int(mask.fraction * (1 << 64))


def _sqlite_values(column):
    # Preserve NaN vs null and unsigned integers outside SQLite's signed range.
    dtype = column.type
    if pa.types.is_floating(dtype) or pa.types.is_uint64(dtype):
        signed = {16: pa.int16(), 32: pa.int32(), 64: pa.int64()}[dtype.bit_width]
        return column.view(signed).to_pylist()
    values = column.to_pylist()
    if (pa.types.is_integer(dtype) or pa.types.is_boolean(dtype) or pa.types.is_string(dtype)
            or pa.types.is_binary(dtype)):
        return values
    # Additional model input columns can contain nonnumeric metadata.
    return [None if value is None else pickle.dumps(value, protocol=5) for value in values]


def _index_pairs(db, source, table, schema):
    if isinstance(source, pa.Table):
        actual = source.schema
    else:
        parquet = pq.ParquetFile(source)
        actual = parquet.schema_arrow
    if (sorted(actual.names) != sorted(schema.names) or
            any(actual.field(f.name).type != f.type for f in schema)):
        raise ValueError("Incompatible pair feature schema for masking")

    keys = KEYS["pairs"]
    features = [name for name in schema.names if name not in keys]
    names = [*keys, *features]
    columns = ", ".join([*keys, *(f"f{i}" for i in range(len(features)))])
    db.execute(f"CREATE TABLE {table} ({columns}, PRIMARY KEY ({PAIR_KEYS})) WITHOUT ROWID")
    placeholders = ", ".join("?" for _ in names)
    batches = (source.select(names).to_batches(max_chunksize=8192) if isinstance(source, pa.Table)
               else parquet.iter_batches(columns=names, batch_size=8192))
    for batch in batches:
        try:
            values = [_sqlite_values(col) for col in batch.columns]
            db.executemany(f"INSERT INTO {table} VALUES ({placeholders})", zip(*values))
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Duplicate or null pair key in {table}") from exc


def _check_mask(db, mask, features, maskable):
    for left, right in (("original", "masked"), ("masked", "original")):
        difference = db.execute(f"SELECT {PAIR_KEYS} FROM {left} EXCEPT "
                                f"SELECT {PAIR_KEYS} FROM {right} LIMIT 1")
        if key := difference.fetchone():
            raise ValueError(f"Mask {mask.fraction}: pair key mismatch (entry–reference), {key} only in {left}")

    @lru_cache(maxsize=4096)
    def masked_entry(paper, citation):
        return is_masked(paper, citation, mask)

    db.create_function("masked_entry", 2, masked_entry)
    checks = []
    for idx, name in enumerate(features):
        expected = f"o.f{idx}"
        if name in maskable:
            expected = f"CASE WHEN masked_entry(o.arxiv_id, o.citation_key) THEN NULL ELSE {expected} END"
        checks.append(f"WHEN m.f{idx} IS NOT ({expected}) THEN {idx}")
    mismatch = "CASE " + " ".join(checks) + " END"
    row = db.execute(f"SELECT {PAIR_KEYS}, {mismatch} AS differing_feature FROM original o "
                     f"JOIN masked m USING ({PAIR_KEYS}) WHERE differing_feature IS NOT NULL LIMIT 1").fetchone()
    if row:
        raise ValueError(f"Mask {mask.fraction}: feature mismatch for {row[:3]} in {features[row[3]]}")


@contextmanager
def mask_validator(original, schema, maskable=("arxiv_id_match",), *, temp_dir=None):
    """Index the baseline once and compare each mask level by key, independent of row order."""
    features = [name for name in schema.names if name not in KEYS["pairs"]]
    with tempfile.TemporaryDirectory(dir=temp_dir) as tmp, closing(
        sqlite3.connect(Path(tmp) / "pairs.db")
    ) as db:
        _index_pairs(db, original, "original", schema)

        def check(masked, mask):
            _index_pairs(db, masked, "masked", schema)
            try:
                _check_mask(db, mask, features, maskable)
            finally:
                db.execute("DROP TABLE masked")

        yield check
