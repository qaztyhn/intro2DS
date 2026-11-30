"""Output impact of per-version diagnostics from gathering, hierarchy and bibliography."""
import re

_IMPACT = {
    "ROOT_FROM_DERIVED_ASSET": "affects_output",
    "BIBITEM_REPEATED_AUTHOR_UNRESOLVED": "affects_output",
    "BIBITEM_YEAR_UNRESOLVED": "affects_output",
    "BIB_SOURCE_CONFLICT": "affects_output",
    "BIB_DUPLICATE_FIELD_DIFFERENT": "affects_output",
    "BIB_DUPLICATE_FIELD_IDENTICAL": "info",
    "BIB_DUPLICATE_ENTRY_IDENTICAL": "info",
    "ENCODING_LATIN1_FALLBACK": "affects_output",
    "MISSING_CITATION_KEYS": "affects_output",
    # Bibliography-unification diagnostics are publication-level review signals;
    # do not silently reinterpret actual metadata conflicts as mere information.
    "BIB_UNIFY_FIELD_CONFLICT": "affects_output",
    "BIB_UNIFY_KEY_COLLISION": "affects_output",
    "BIB_UNIFY_KEY_MAPPING_CONFLICT": "affects_output",
    "BIB_UNIFY_MISSING_KEY": "affects_output",
    "BIB_UNIFY_AMBIGUOUS_MATCH": "affects_output",
    "BIB_UNIFY_POSSIBLE_DUPLICATE": "info",
    "DEDUP_STRUCTURAL_OCCURRENCE": "info",
    "DEDUP_CYCLE_AVOIDED": "info",
    "DEDUP_UNKNOWN_KIND": "affects_output",
    "DEDUP_INVALID_ROOT": "affects_output",
}

# Includes BibTeX inputs from which normalization derives an exported value.
_OUTPUT_FIELDS = {"title", "author", "authors", "year", "date", "doi", "journal",
                  "journaltitle", "url", "urlraw", "entry_type", "note", "howpublished",
                  "crossref", "arxiv_id", "citation_key"}
_CODE = re.compile(r"([A-Z][A-Z0-9_]+)(?=[:\s]|$)")


def duplicate_field_warning(key, name, kept, discarded):
    code = "BIB_DUPLICATE_FIELD_IDENTICAL" if kept == discarded else "BIB_DUPLICATE_FIELD_DIFFERENT"
    return f"{code} key={key} field={name}: duplicate field {name!r} ignored (first kept)"


def classify(message, *, missing_keys=False):
    """Return (code, impact). Only interpret codes at the start of a diagnostic."""
    context = re.match(r"^(?:\S+v\d+|\[\S+ v\d+\]) stage=(\w+)(?: |: )", message)
    payload = message[context.end():] if context else message
    if context and context[1] == "bib_parse" and payload.startswith("file="):
        payload = payload.partition(": ")[2]
    fallback = "BIBLIOGRAPHY_WARNINGS"
    if payload.startswith("RECOVERY_CONVERSION_WARNING: "):
        payload = payload.removeprefix("RECOVERY_CONVERSION_WARNING: ")
        payload = re.sub(r"^.*?\.bbl: ", "", payload, count=1, flags=re.I)
        fallback = "RECOVERY_CONVERSION_WARNING"
    # Accept structured codes from the new emission format AND the historical
    # (unclassified) 5,000-paper logs. These remain separate from version-level
    # bibliographic extraction diagnostics.
    unification = re.search(r"stage=bib_unify(?: v\d+)?: (.*)$", message)
    if unification:
        rest = unification[1]
        if rest.startswith("BIB_UNIFY_"):
            match = _CODE.match(rest)
            code = match[1] if match else fallback
        elif re.match(r"conflicting '(?:title|authors|year|doi|journal|url)' for key ", rest):
            code = "BIB_UNIFY_FIELD_CONFLICT"
        elif rest.startswith("possible duplicate (not merged): "):
            code = "BIB_UNIFY_POSSIBLE_DUPLICATE"
        elif rest.startswith("key ") and "already used by a different entry" in rest:
            code = "BIB_UNIFY_KEY_COLLISION"
        elif rest.startswith("key ") and "defined twice with different content" in rest:
            code = "BIB_UNIFY_KEY_MAPPING_CONFLICT"
        elif rest.startswith("entry without citation key; "):
            code = "BIB_UNIFY_MISSING_KEY"
        else:
            code = fallback
    elif re.match(r"^v\d+: (?:status .* but root is None|status 'no_tex' but a root was given|root kind is )", message):
        code = "DEDUP_INVALID_ROOT"
    elif re.match(r"^v\d+: DEDUP_(?:STRUCTURAL_OCCURRENCE|CYCLE_AVOIDED|UNKNOWN_KIND|INVALID_ROOT): ", message):
        code = re.search(r"DEDUP_[A-Z_]+", message).group(0)
    elif re.match(r"^v\d+: .* distinct structural occurrence in this version; created a separate element$", message):
        code = "DEDUP_STRUCTURAL_OCCURRENCE"
    elif re.match(r"^v\d+: .* reuse would create a cycle; created a separate element$", message):
        code = "DEDUP_CYCLE_AVOIDED"
    elif re.match(r"^v\d+: unknown kind ", message):
        code = "DEDUP_UNKNOWN_KIND"
    else:
        match = _CODE.match(payload)
        code = match[1] if match else fallback
    if code == "AMSREFS_UNSUPPORTED_FIELD":
        field = re.fullmatch(r"AMSREFS_UNSUPPORTED_FIELD key=\S+ field=([\w-]+)", payload)
        if field and field[1].lower() not in _OUTPUT_FIELDS:
            return code, "info"
    if code == "MISSING_BIB_RESOURCE" and not missing_keys:
        return code, "info"
    return code, _IMPACT.get(code, "affects_output")


def diagnostic_codes(messages, *, missing_keys=False):
    reasons, info = set(), set()
    for message in messages:
        if re.match(r"^\S+v\d+ stage=root_selection reason=", message):
            continue  # User-provided provenance, not a diagnostic.
        code, impact = classify(message, missing_keys=missing_keys)
        (info if impact == "info" else reasons).add(code)
    return sorted(reasons), sorted(info)
