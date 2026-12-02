"""Count overlapping sources of noise in reference titles."""
import argparse
import html
import json

import pyarrow.dataset as ds

from ..features import MARKUP_TAG, PLACEHOLDER_TITLES, PREAMBLE_COMMAND, _title_words


def title_noise_stats(titles):
    counts = dict(total=0, markup=0, html_entity=0, latex_preamble=0,
                  placeholder=0, empty_after_normalization=0)
    for title in titles:
        raw = title or ''
        decoded = html.unescape(raw)
        words = _title_words(raw)
        placeholder = words in PLACEHOLDER_TITLES
        counts['total'] += 1
        counts['markup'] += bool(MARKUP_TAG.search(decoded))
        counts['html_entity'] += decoded != raw
        counts['latex_preamble'] += bool(PREAMBLE_COMMAND.search(decoded))
        counts['placeholder'] += placeholder
        counts['empty_after_normalization'] += not words or placeholder
    return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--references', required=True, help='Parquet file or dataset with ref_title')
    args = parser.parse_args(argv)
    batches = ds.dataset(args.references, format='parquet').to_batches(columns=['ref_title'])
    titles = (title for batch in batches for title in batch.column(0).to_pylist())
    print(json.dumps(title_noise_stats(titles)))


if __name__ == '__main__':
    main()
