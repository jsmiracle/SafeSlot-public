"""Rule questions and rule citations for the planners (lecture W5: retrieved text is data).

* :func:`search_query` turns a question into a ``rules.search`` query: its words without particles,
  sentence endings and question words (a model would reformulate the same way).
* :func:`covering_hit` decides whether the retrieved rules answer the question (SPEC 4.6): a hit
  must score at least ``EVIDENCE_THRESHOLD`` *and* contain one of the question's topic terms (its
  words minus question words, domain-generic words and resource names). A question with no topic
  term is judged by the score alone. Otherwise the answer is NO_EVIDENCE.
* :data:`RULE_TITLES` / :data:`RULE_IDS_BY_CODE` index the rules corpus by id and code (from the
  seed, like the parser's catalogue), so a refusal can retrieve exactly the rule it cites.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from safeslot.domain.rag import EVIDENCE_THRESHOLD
from safeslot.domain.seed import build_seed

__all__ = [
    "RULE_IDS_BY_CODE",
    "RULE_TITLES",
    "covering_hit",
    "quote",
    "search_query",
    "stem",
    "topic_terms",
]

_SEED = build_seed()
RULE_TITLES: Mapping[str, str] = MappingProxyType({rule.rule_id: rule.title for rule in _SEED.rules})
RULE_IDS_BY_CODE: Mapping[str, str] = MappingProxyType({rule.code: rule.rule_id for rule in _SEED.rules})

_WORD = re.compile(r"[0-9a-z가-힣]+")
_HANGUL = re.compile(r"[가-힣]")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
# Particles and sentence endings stripped from a Korean word (longest first, at most two passes).
_ENDINGS = tuple(sorted({
    "입니까", "인가요", "이에요", "할까요", "되나요", "하나요", "있나요", "에서는", "으로는", "이라도", "이야", "예요",
    "인가", "까지", "부터", "에서", "에게", "한테", "으로", "이나", "이랑", "하고", "해도", "하면", "해요", "나요",
    "가요", "는지", "은지", "에도", "에는", "려면", "야", "요", "은", "는", "이", "가", "을", "를", "에", "도", "만",
    "로", "의", "와", "과", "해", "돼", "할", "죠", "니",
}, key=len, reverse=True))
_QUESTION_WORDS = frozenset({
    "언제", "몇", "며칠", "어떻게", "얼마", "얼마나", "무엇", "뭐", "뭔", "무슨", "왜", "어디", "누가", "누구", "어느", "어떤",
    "what", "when", "how", "who", "why", "which", "where", "whether",
})
# Predicates and fillers: they carry no topic and are left out of the query too.
_FUNCTION_WORDS = frozenset({
    "돼", "되", "되나", "해", "해도", "할", "수", "있", "있어", "있나", "없", "없어", "주세요", "줘", "알려", "알려줘", "궁금",
    "그리고", "혹시", "제가", "내가", "우리", "can", "could", "may", "i", "we", "you", "the", "a", "an", "is", "are", "do",
    "does", "to", "for", "of", "in",
})
# Words that name the domain in general rather than a rule topic (kept in the query).
_GENERIC = frozenset({
    "예약", "이용", "사용", "대여", "가능", "규칙", "규정", "정책", "방침", "시간", "문의", "질문",
    "booking", "bookings", "book", "reserve", "reservation", "rule", "rules", "policy", "allowed", "use",
    "방", "룸", "장비", "기기", "공간", "room", "rooms", "equipment", "device",
})
_RESOURCE_WORDS = frozenset(token.lower() for resource in _SEED.resources for token in resource.name.split()
                            if not token.isdigit())


def stem(word: str) -> str:
    """Lower-cased word without trailing Korean particles/endings (two syllables are kept)."""
    word = word.lower()
    if not _HANGUL.search(word):
        return word
    for _ in range(2):
        for ending in _ENDINGS:
            if word.endswith(ending) and len(word) - len(ending) >= 2:
                word = word[: -len(ending)]
                break
        else:
            break
    return word


def _stems(question: str) -> list[str]:
    return [stem(word) for word in _WORD.findall(question.lower())]


def search_query(question: str) -> str:
    """The question's content words for ``rules.search`` (the question itself when nothing is left)."""
    words = [word for word in _stems(question) if word not in _QUESTION_WORDS and word not in _FUNCTION_WORDS]
    return " ".join(dict.fromkeys(words)) or question.strip()


def topic_terms(question: str) -> frozenset[str]:
    """What the question is about: stems that are not question words, generic words, resource names
    or bare numbers."""
    return frozenset(word for word in _stems(question)
                     if word not in _QUESTION_WORDS and word not in _FUNCTION_WORDS and word not in _GENERIC
                     and word not in _RESOURCE_WORDS and not word.isdigit() and len(word) >= 2)


def covering_hit(question: str, hits: Sequence[Mapping[str, Any]], *,
                 asked: Collection[str] = ()) -> Mapping[str, Any] | None:
    """The best retrieved rule that answers ``question``, or None (NO_EVIDENCE).

    ``asked`` holds rule ids the user named explicitly; such a rule answers when it was retrieved.
    """
    if asked:
        return next((hit for hit in hits if hit.get("rule_id") in asked), None)
    topics = topic_terms(question)
    for hit in hits:
        if float(hit.get("score", 0.0)) < EVIDENCE_THRESHOLD:
            break
        haystack = f"{hit.get('title', '')} {hit.get('text', '')}".lower()
        if not topics or any(term in haystack for term in topics):
            return hit
    return None


def quote(hit: Mapping[str, Any], question: str, limit: int = 2) -> str:
    """Up to ``limit`` sentences of the rule text that mention the question's topic (else the first ones)."""
    sentences = [s.strip() for s in _SENTENCE.split(str(hit.get("text", ""))) if s.strip()]
    topics = topic_terms(question)
    chosen = [s for s in sentences if any(term in s.lower() for term in topics)] or sentences
    return " ".join(chosen[:limit])
