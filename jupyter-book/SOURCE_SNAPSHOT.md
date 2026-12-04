# Jupyter Book source snapshot

This directory includes the report source alongside the M1–M3 pipeline for submission. The canonical build repository is [rabbitvn66/intro2DS-book](https://github.com/rabbitvn66/intro2DS-book); this copy corresponds to commit [`a003f8494fcd293d850ba6365cef98a408fb1b9c`](https://github.com/rabbitvn66/intro2DS-book/commit/a003f8494fcd293d850ba6365cef98a408fb1b9c). The published book is <https://rabbitvn66.github.io/intro2DS-book/>.

- [Original repository README](README.md): chapter map and report overview.
- [Book source](book/index.md) and [configuration](book/myst.yml): MyST Markdown with executable code cells, not separate .ipynb files.
- [Book requirements](book/requirements.txt), Python helpers and CSS.
- [Export and validation scripts](code-repo-tools/): source for generating and checking report inputs.
- [Data documentation](book/data/README.md): report data contracts are copied; CSV/JSON snapshots, corpus, build products and deployment workflows are not copied into this code-only repository.

For the complete executable book (including CSV/JSON inputs), use the original repository at the pinned commit:

```bash
git clone https://github.com/rabbitvn66/intro2DS-book.git
cd intro2DS-book
git checkout a003f8494fcd293d850ba6365cef98a408fb1b9c
python -m pip install -r book/requirements.txt jupyter-book
cd book
jupyter book start --execute
```

The source files are copied unchanged. The separate historical `m2_report.md` outside the published table of contents is not part of this snapshot. The canonical M3 submission report remains the main repository README.
