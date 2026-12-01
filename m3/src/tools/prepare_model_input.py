"""Build run_tv3 inputs for the publications in a completed labeling split."""
import argparse
import json
from contextlib import closing
from decimal import Decimal
from pathlib import Path, PureWindowsPath
import shutil
import sqlite3
import tempfile

import pyarrow.dataset as ds
import pyarrow.parquet as pq

from m3.src.contracts import KEYS, MaskConfig, validate_table
from m3.src.features import prepare_pairs
from m3.src.pairing import sha256


def _filter_papers(source, destination, ids):
    dataset = ds.dataset(source, format="parquet")
    batches = dataset.to_batches(filter=ds.field("arxiv_id").isin(ids), batch_size=32768)
    with pq.ParquetWriter(destination, dataset.schema) as writer:
        for batch in batches:
            writer.write_batch(batch)


def _index_keys(db, path, table):
    db.execute(f"CREATE TABLE {table} (paper TEXT, citation TEXT, ref TEXT, "
               "PRIMARY KEY (paper, citation, ref)) WITHOUT ROWID")
    for batch in pq.ParquetFile(path).iter_batches(columns=KEYS["pairs"], batch_size=32768):
        rows = zip(*(column.to_pylist() for column in batch.columns))
        try:
            db.executemany(f"INSERT INTO {table} VALUES (?, ?, ?)", rows)
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Duplicate or null pair key in {path}") from exc


def _input_digest(manifest, name):
    # Labeling records absolute source paths. A verified copy may have moved.
    digests = {digest for path, digest in manifest.get("input_sha256", {}).items()
               if PureWindowsPath(path).name == name}
    if len(digests) != 1:
        raise ValueError(f"[labeling manifest] missing or ambiguous {name} checksum")
    return digests.pop()


def _verify(path, name, expected):
    if not expected or sha256(path) != expected:
        raise ValueError(f"[labeling manifest] mismatched {name} checksum")


def prepare_model_input(*, labeling_dir, pairs_path, queries_path, output_dir,
                        mask_fractions=(), bibtex_path=None, catalog_dir=None, seed=2026):
    output, labeling = Path(output_dir), Path(labeling_dir)
    fractions = list(mask_fractions)
    if fractions and (bibtex_path is None or catalog_dir is None):
        raise ValueError("Mask generation requires --bibtex-path and --catalog-dir")
    if len(fractions) != len(set(fractions)) or any(not 0 <= f <= 1 for f in fractions):
        raise ValueError("Mask fractions must be distinct and within [0, 1]")
    manifest = json.loads((labeling / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("complete") is not True:
        raise ValueError("[labeling manifest] expected complete=true")
    inputs = [(path, name, _input_digest(manifest, name)) for path, name in
              ((pairs_path, "pairs.parquet"), (queries_path, "queries.parquet"))]
    for path, name, expected in inputs:
        _verify(path, name, expected)
    output.mkdir(parents=True, exist_ok=False)
    try:
        for name in ("labels.parquet", "splits.parquet"):
            shutil.copyfile(labeling / name, output / name)
            _verify(output / name, name, manifest.get("output_sha256", {}).get(name))
        splits = pq.read_table(output / "splits.parquet")
        validate_table("splits", splits)
        ids = splits["arxiv_id"].to_pylist()
        for path, name, expected in inputs:
            _filter_papers(path, output / name, ids)
            _verify(path, name, expected)
        if fractions:
            with tempfile.TemporaryDirectory(dir=output) as tmp, closing(
                sqlite3.connect(Path(tmp) / "keys.db")
            ) as db:
                _index_keys(db, output / "pairs.parquet", "original")
                for f in fractions:
                    suffix = format(Decimal(str(f)).normalize(), "f")
                    folder = output / "masked_pairs_dir" / f"mask_{suffix}"
                    prepare_pairs(catalog_dir=catalog_dir, bibtex_path=bibtex_path,
                                  publication_ids=ids, output_dir=folder,
                                  mask=MaskConfig(fraction=f, seed=seed))
                    _index_keys(db, folder / "pairs.parquet", "masked")
                    for left, right in (("original", "masked"), ("masked", "original")):
                        difference = db.execute(f"SELECT * FROM {left} EXCEPT SELECT * FROM {right} LIMIT 1")
                        if key := difference.fetchone():
                            raise ValueError(f"Mask {f}: pair key mismatch, {key} only in {left}")
                    db.execute("DROP TABLE masked")
    except BaseException:
        shutil.rmtree(output)
        raise
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("labeling-dir", "pairs-path", "queries-path", "output-dir"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--mask-fractions", nargs="+", type=float, default=[])
    parser.add_argument("--bibtex-path", type=Path)
    parser.add_argument("--catalog-dir", type=Path)
    parser.add_argument("--seed", type=int, default=2026)
    prepare_model_input(**vars(parser.parse_args(argv)))


if __name__ == "__main__":
    main()
