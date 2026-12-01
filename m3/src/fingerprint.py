"""Versioned title fingerprints; legacy v1 is frozen at commit 372cea6."""
import hashlib
import html
import re
import unicodedata

_ACCENTS = {'\'': '\u0301', '`': '\u0300', '"': '\u0308', '^': '\u0302',
            '~': '\u0303', '=': '\u0304', '.': '\u0307', 'c': '\u0327',
            'v': '\u030c', 'u': '\u0306', 'H': '\u030b', 'r': '\u030a',
            'k': '\u0328', 'b': '\u0331', 'd': '\u0323'}
_ACCENT_RE = re.compile(r"\\(['`\"^~=.]|[cvuHrkbd](?![A-Za-z]))\s*\{?([A-Za-z])\}?")
_LATEX_LETTERS = {'ae': 'ae', 'AE': 'AE', 'oe': 'oe', 'OE': 'OE', 'ss': 'ss',
                  'o': 'o', 'O': 'O', 'l': 'l', 'L': 'L', 'i': 'i', 'j': 'j'}
_FORMAT_RE = re.compile(r'\\(?:textbf|textit|texttt|textsc|emph|mathrm|mathbf|mathit|operatorname|protect|bfseries|itshape)\b')
MARKUP_TAG = re.compile(r'</?[A-Za-z][^>]*>')
PREAMBLE_COMMAND = re.compile(r'\\(?:documentclass|usepackage)\b')
_PREAMBLE = re.compile(PREAMBLE_COMMAND.pattern + r'\s*(?:\[[^\]]*\]\s*)?\{[^{}]*\}'
                       r'|\\(?:begin|end)\s*\{document\}')
_MATH = re.compile(r'(?<!\\)\$((?:\\.|[^$\\])*)(?<!\\)\$', re.DOTALL)
# Extend with verified publisher placeholders in normalized form.
PLACEHOLDER_TITLES = frozenset({'oup accepted manuscript'})

# Unicode forms and TeX control words share a canonical spelling.
_GREEK = {}
for _forms, _name, *_aliases in (
    ('α', 'alpha'), ('β', 'beta'), ('γ', 'gamma'), ('δ', 'delta'),
    ('εϵ', 'epsilon', 'varepsilon'), ('ζ', 'zeta'), ('η', 'eta'),
    ('θϑ', 'theta', 'vartheta'), ('ι', 'iota'), ('κϰ', 'kappa', 'varkappa'),
    ('λ', 'lambda'), ('μ', 'mu'), ('ν', 'nu'), ('ξ', 'xi'), ('ο', 'omicron'),
    ('πϖ', 'pi', 'varpi'), ('ρϱ', 'rho', 'varrho'), ('σς', 'sigma', 'varsigma'),
    ('τ', 'tau'), ('υ', 'upsilon'), ('φϕ', 'phi', 'varphi'), ('χ', 'chi'),
    ('ψ', 'psi'), ('ω', 'omega'),
):
    _GREEK.update(dict.fromkeys((*_forms, _name, *_aliases), _name))

_TEX_COMMAND = re.compile(r'(\\ensuremath\s*)?\\([A-Za-z]+)(\s*)')


def _greek_command(match):
    name = _GREEK.get(match[2].lower())
    if name is None:
        return match[0]
    # A bare control word consumes its delimiter. For an unbraced
    # \ensuremath argument the following space belongs to the outer title.
    return name + (match[3] if match[1] else '')



def _plain(value: str | None) -> str:
    if not value:
        return ''
    s = _ACCENT_RE.sub(lambda m: m[2] + _ACCENTS[m[1]], value)
    s = re.sub(r'\\([A-Za-z]+)\b', lambda m: _LATEX_LETTERS.get(m[1], m[0]), s)
    s = _FORMAT_RE.sub('', s)
    s = re.sub(r'\\([&%_#$])', r'\1', s)
    s = s.replace('~', ' ')
    s = unicodedata.normalize('NFKD', s.casefold())
    return ''.join(c for c in s if not unicodedata.combining(c))


def _words(s: str) -> str:
    s = s.replace('{', '').replace('}', '')
    return ' '.join(''.join(c if c.isalnum() else ' ' for c in s).split())


def _title_words(title: str | None) -> str:
    """Normalized title before publisher placeholders are treated as missing."""
    s = MARKUP_TAG.sub('', html.unescape(title or ''))
    s = _PREAMBLE.sub('', s)
    s = _TEX_COMMAND.sub(_greek_command, s)
    s = re.sub(r'\\ensuremath\b', '', s)
    s = _MATH.sub(lambda m: re.sub(r'[_^{}\s]', '', _plain(m[1])), s)
    # Fold again after compatibility decomposition (e.g. mathematical capitals).
    s = _plain(s).casefold()
    return _words(''.join(_GREEK.get(c, c) for c in s))


def _legacy_normalize_title(title: str | None) -> str:
    """Normalize model and labeling titles, treating placeholders as missing."""
    words = _title_words(title)
    return '' if words in PLACEHOLDER_TITLES else words



def legacy_title_fingerprint(title):
    return hashlib.sha1(_legacy_normalize_title(title).encode("utf-8")).hexdigest()[:12]


def title_fingerprint(title):
    """Stable v2, independent of matching feature normalization."""
    s = unicodedata.normalize("NFKD", (title or "").casefold())
    return hashlib.sha1("".join(c for c in s if c.isalnum()).encode("utf-8")).hexdigest()[:12]
