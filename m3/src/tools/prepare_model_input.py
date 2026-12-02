"""Build run_tv3 inputs for the publications in a completed labeling split."""
import argparse
import json
from pathlib import Path, PureWindowsPath
import shutil

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from m3.src.contracts import MaskConfig, validate_table
from m3.src.features import PAIR_SCHEMA, prepare_pairs
from m3.src.labels import canonical_table, selected_publication_batches
from m3.src.masking import mask_fraction_name, mask_validator
from m3.src.pairing import sha256
from m3.src.provenance import bibtex_checksums, checksums_match

LABELING_TABLES = ("labels.parquet", "splits.parquet", "manual_publications.parquet", "auto_publications.parquet")


def _filter_papers(source, destination, ids):
    dataset = ds.dataset(source, format="parquet")
    with pq.ParquetWriter(destination, dataset.schema) as writer:
        for batch in selected_publication_batches(dataset, ids):
            writer.write_table(canonical_table(destination.stem, pa.Table.from_batches([batch])))


def _input_digest(manifest, name):
    if "input_table_sha256" in manifest:
        return manifest["input_table_sha256"].get(name)
    # Older labeling runs record absolute source paths. A verified copy may have moved.
    digests = {digest for path, digest in manifest.get("input_sha256", {}).items()
               if PureWindowsPath(path).name == name}
    if len(digests) != 1:
        raise ValueError(f"[labeling manifest] missing or ambiguous {name} checksum")
    return digests.pop()


def _verify(path, name, expected):
    if not expected or sha256(path) != expected:
        raise ValueError(f"[labeling manifest] mismatched {name} checksum")


def _mask_source_hashes(manifest, bibtex_path, catalog_dir):
    """Verify the original raw snapshot, even if a change leaves features equal."""
    snapshot = manifest.get("matching_snapshot") or {}
    bibtex_path, catalog_dir = Path(bibtex_path), Path(catalog_dir)
    actual = {"bibtex": bibtex_checksums(bibtex_path)}
    if not checksums_match(actual["bibtex"], snapshot.get("bibtex_sha256"), single_file=bibtex_path.is_file()):
        raise ValueError("[mask snapshot] bibtex checksum differs from labeling snapshot")
    for name in ("papers", "references", "queries", "crawl_status"):
        filename = f"{name}.parquet"
        expected = (snapshot.get(f"{name}_sha256") if name in ("papers", "references")
                    else _input_digest(manifest, filename))
        digest = sha256(catalog_dir / filename)
        if not expected or digest != expected:
            raise ValueError(f"[mask snapshot] {name} checksum differs from labeling snapshot")
        actual[name] = {filename: digest}
    return actual


def prepare_model_input(*, labeling_dir, pairs_path, queries_path, output_dir,
                        mask_fractions=(), bibtex_path=None, catalog_dir=None, seed=2026):
    output, labeling = Path(output_dir), Path(labeling_dir)
    fractions = list(mask_fractions)
    if fractions and (bibtex_path is None or catalog_dir is None):
        raise ValueError("Mask generation requires --bibtex-path and --catalog-dir")
    if len(fractions) != len(set(fractions)) or any(not 0 <= f <= 1 for f in fractions):
        raise ValueError("Mask fractions must be distinct and within [0, 1]")
    label_manifest_path = labeling / "manifest.json"
    manifest_bytes = label_manifest_path.read_bytes()
    import hashlib
    label_manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    manifest = json.loads(manifest_bytes)
    if manifest.get("complete") is not True:
        raise ValueError("[labeling manifest] expected complete=true")
    mask_sources = _mask_source_hashes(manifest, bibtex_path, catalog_dir) if fractions else None
    copied_names = [*LABELING_TABLES]
    if manifest.get("output_sha256", {}).get("label_meta.csv"):
        copied_names.append("label_meta.csv")
    inputs = [(path, name, _input_digest(manifest, name)) for path, name in
              ((pairs_path, "pairs.parquet"), (queries_path, "queries.parquet"))]
    for path, name, expected in inputs:
        _verify(path, name, expected)
    output.mkdir(parents=True, exist_ok=False)
    try:
        for name in copied_names:
            if not manifest.get("output_sha256", {}).get(name):
                raise ValueError(f"[labeling manifest] missing {name} checksum; rerun labeling with verified registries")
            shutil.copyfile(labeling / name, output / name)
            _verify(output / name, name, manifest.get("output_sha256", {}).get(name))
        splits = pq.read_table(output / "splits.parquet")
        validate_table("splits", splits)
        ids = splits["arxiv_id"].to_pylist()
        for path, name, expected in inputs:
            _filter_papers(path, output / name, ids)
            _verify(path, name, expected)
        if fractions:
            with mask_validator(output / "pairs.parquet", PAIR_SCHEMA, temp_dir=output) as check:
                for f in fractions:
                    suffix = mask_fraction_name(f)
                    folder = output / "masked_pairs_dir" / f"mask_{suffix}"
                    mask = MaskConfig(fraction=f, seed=seed)
                    prepare_pairs(catalog_dir=catalog_dir, bibtex_path=bibtex_path,
                                  publication_ids=ids, output_dir=folder,
                                  mask=mask)
                    check(folder / "pairs.parquet", mask)
        if sha256(label_manifest_path) != label_manifest_sha256:
            raise ValueError("[labeling manifest] changed during model input preparation")
        for path, name, expected in inputs:
            _verify(path, name, expected)
        for name in copied_names:
            _verify(labeling / name, name, manifest.get("output_sha256", {}).get(name))
            _verify(output / name, name, manifest.get("output_sha256", {}).get(name))
        if fractions and _mask_source_hashes(manifest, bibtex_path, catalog_dir) != mask_sources:
            raise ValueError("[mask snapshot] input checksums changed during model input preparation")
        prepared = {
            "stage": "prepare_model_input", "version": 1,
            "labeling_manifest_sha256": label_manifest_sha256,
            "source_sha256": {name: expected for _, name, expected in inputs} |
                             {name: manifest["output_sha256"][name] for name in copied_names},
            "output_sha256": {name: sha256(output / name) for name in
                              ("pairs.parquet", "queries.parquet", *copied_names)},
            "mask_source_sha256": mask_sources,
        }
        (output / "manifest.json").write_text(json.dumps(prepared, indent=2, sort_keys=True) + "\n",
                                              encoding="utf-8")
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
