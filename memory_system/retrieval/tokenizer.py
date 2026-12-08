"""Bilingual (Chinese–English) text analysis for full-text search.

Pure functions, standard library only. They turn memory text into index
tokens and a search query into a safe FTS5 match expression; the store's
in-memory index (store/search/fulltext.py) uses both, so text and queries are always
analyzed the same way.

Rules (Stage 3, Lesson 2):
- NFKC, then casefold: full-width "ＡＩ" equals "AI" equals "ai".
- Word characters are split into runs of CJK characters (Han, kana) and runs
  of everything else (Latin letters, digits, other scripts).
- A CJK run is indexed as its single characters plus each pair of
  neighbors ("北京烤鸭" -> 北 京 烤 鸭 北京 京烤 烤鸭), so one- and
  two-character Chinese queries work and longer ones match as phrases.
- Any other run is one whole word ("Ivy今天说cheesecake" -> ivy, 今, 天, 说,
  今天, 天说, cheesecake), so "AI" never matches inside "said".
- Punctuation, spaces and emoji only separate; they are never searchable
  (an emoji-only query raises ValidationError).
- Not handled (review L1): Korean particles ("서울" does not find "서울에서"),
  stemming, synonyms, traditional/simplified folding.

Every query term is emitted in double quotes and contains only word
characters, so a query can never inject FTS5 syntax.
"""

from __future__ import annotations

import re
import unicodedata
from typing import List, Tuple

from ..errors import ValidationError

# Han (with extensions and compatibility ideographs), the ideographic marks
# 々 〆 〇, and Japanese kana.
_CJK_CLASS = (
    "[\u3005-\u3007\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    "\U00020000-\U0003134f]"
)
_CJK = re.compile(_CJK_CLASS)
_WORD = re.compile(r"[^\W_]+")
# Inside one word: a run of CJK characters, or a run of anything else.
_RUN = re.compile(f"{_CJK_CLASS}+|(?:(?!{_CJK_CLASS}).)+")

MAX_QUERY_CHARS = 500   # longer queries are rejected
MAX_QUERY_TERMS = 24    # mode "all": more raises; mode "any": extras are ignored
PREFIX_MIN_LENGTH = 4   # a non-CJK word this long also matches longer words
SEARCH_MODES = ("all", "any")


def normalize(text: str) -> str:
    """NFKC + casefold: the one normalization for stored text and queries.

    Casefolding Turkish "İ" leaves "i" plus a combining dot, which is not a
    word character and would split "İstanbul" (review L1); it becomes "i".
    """
    return unicodedata.normalize("NFKC", text).casefold().replace("i\u0307", "i")


def segments(text: str) -> List[Tuple[bool, str]]:
    """Normalized runs as (is_cjk, run), in text order."""
    runs = []
    for word in _WORD.findall(normalize(text)):
        runs.extend((_is_cjk(run[0]), run) for run in _RUN.findall(word))
    return runs


def index_tokens(text: str) -> str:
    """Space-separated tokens to store in the index for one memory text."""
    tokens = []
    for is_cjk, run in segments(text):
        if is_cjk:
            tokens.extend(run)
            tokens.extend(_pairs(run))
        else:
            tokens.append(run)
    return " ".join(tokens)


def match_expression(query: str, mode: str = "all") -> str:
    """A safe FTS5 MATCH expression for ``query``.

    mode "all": every word and every CJK run must appear (a CJK run as an
    exact phrase). mode "any": any term may match; long CJK runs are split
    into their character pairs so partial overlap still ranks.
    Raises ValidationError when the query has nothing searchable.
    """
    if not isinstance(query, str):
        raise ValidationError("query must be a string")
    if len(query) > MAX_QUERY_CHARS:
        raise ValidationError(f"query exceeds {MAX_QUERY_CHARS} characters")
    if mode not in SEARCH_MODES:
        raise ValidationError(f"mode must be one of {SEARCH_MODES}")
    terms = []
    for is_cjk, run in segments(query):
        if not is_cjk:
            prefix = len(run) >= PREFIX_MIN_LENGTH and not run.isdigit()
            terms.append(f'"{run}"*' if prefix else f'"{run}"')
        elif len(run) == 1:
            terms.append(f'"{run}"')
        elif mode == "all":
            terms.append('"' + " ".join(_pairs(run)) + '"')
        else:
            terms.extend(f'"{pair}"' for pair in _pairs(run))
    terms = list(dict.fromkeys(terms))
    if mode == "all" and len(terms) > MAX_QUERY_TERMS:
        # Dropping terms would silently widen an all-words search (review L1).
        raise ValidationError(f"query has more than {MAX_QUERY_TERMS} terms; "
                              "shorten it or use mode 'any'")
    terms = terms[:MAX_QUERY_TERMS]
    if not terms:
        raise ValidationError("query has no searchable words")
    return (" AND " if mode == "all" else " OR ").join(terms)


def _is_cjk(char: str) -> bool:
    return _CJK.match(char) is not None


def _pairs(run: str) -> List[str]:
    return [run[i:i + 2] for i in range(len(run) - 1)]
