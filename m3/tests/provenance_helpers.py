"""Real, tiny M2 checksum handoffs for provenance regression fixtures."""
import json

import pyarrow.parquet as pq

from m3.src.contracts import make_table
from m3.src.export import EXTRA_SCHEMAS
from m3.src.provenance import M2_TABLES, bibtex_checksums, sha256


def m2_pairing_fields(root, *, bibtex_path=None):
    root.mkdir(parents=True, exist_ok=True)
    if bibtex_path is None:
        bibtex_path = root / "bibtex.parquet"
        pq.write_table(make_table("bibtex", []), bibtex_path)
    for name in ("elements", "hierarchy"):
        pq.write_table(EXTRA_SCHEMAS[name].empty_table(), root / f"{name}.parquet")
    checksums = {name: bibtex_checksums(bibtex_path if name == "bibtex" else root / f"{name}.parquet")
                 for name in M2_TABLES}
    handoff = root / "tv2_checksums.json"
    handoff.write_text(json.dumps(checksums), encoding="utf-8")
    return {**{f"{name}_sha256": hashes for name, hashes in checksums.items()},
            "m2_manifest_sha256": sha256(handoff)}
