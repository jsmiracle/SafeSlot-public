"""Lexical rule retrieval: TF-IDF + L2-normalised cosine, as in the W5 course code.

Weights follow ``week05_core.TfidfRetriever``: ``tf = 1 + ln(count)``, smoothed
``idf = ln((1 + N) / (1 + df)) + 1``, vectors L2-normalised, score = dot product, ties broken by
``rule_id``. Two additions make it work for a Korean corpus and for "no evidence" decisions:

* Tokeniser: lowercase, split on anything that is not ``[0-9a-z]`` or a Hangul syllable, drop a
  small stop list (English function words like the W5 list, plus Korean interrogatives such as
  몇/누가/언제/어떻게), and for every Hangul token of 3+ characters also emit its character
  bigrams, so ``취소는`` still meets ``취소`` without a morphological analyser.
* Query terms that never occur in the corpus keep their weight (idf with ``df = 0``) in the query
  norm. W5 drops them; keeping them means a question that is mostly about unknown things
  (food, parking, prices, pets) scores low even when one word ("스터디룸") matches. That is what
  lets one threshold, ``EVIDENCE_THRESHOLD``, separate answerable from NO_EVIDENCE questions.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from safeslot.domain.models import Rule, RuleHit, canonical_json

__all__ = ["EVIDENCE_THRESHOLD", "Hit", "TfidfRetriever", "corpus_hash", "tokenize"]

# Calibrated on the SafeSlot corpus (tests/test_domain.py): in-corpus questions score >= 0.16,
# out-of-corpus questions (food, parking, printing cost, pets) score <= 0.11.
EVIDENCE_THRESHOLD = 0.13

_TOKEN = re.compile(r"[0-9a-z가-힣]+")
_HANGUL = re.compile(r"[가-힣]")
_EN_STOPWORDS = frozenset(
    "a an and are am be can do does for from how i in is it many me much my of on or "
    "the there this that to what with you your".split()
)
_KO_STOPWORDS = frozenset(
    "몇 누가 누구 언제 어떻게 얼마 얼마나 뭐 무엇 무슨 어디 왜 있어 있나요 있어요 돼 되나요 돼요 해 해요".split()
)


def tokenize(text: str) -> list[str]:
    """Lowercased word tokens (stop words removed) plus character bigrams of Hangul tokens."""
    terms: list[str] = []
    for token in _TOKEN.findall(text.lower()):
        if token in _EN_STOPWORDS or token in _KO_STOPWORDS:
            continue
        terms.append(token)
        if len(token) >= 3 and _HANGUL.search(token):
            terms.extend(token[i : i + 2] for i in range(len(token) - 1))
    return terms


def corpus_hash(rules: Sequence[Rule]) -> str:
    """sha256 over the canonical JSON of the rules (sorted by ``rule_id``)."""
    payload = [rule.model_dump() for rule in sorted(rules, key=lambda r: r.rule_id)]
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Hit:
    """One retrieved rule and its cosine score (rounded to 4 decimals)."""

    rule_id: str
    code: str
    title: str
    text: str
    score: float

    def as_dict(self) -> RuleHit:
        """Wire form used by ``rules.search``."""
        return {"rule_id": self.rule_id, "code": self.code, "title": self.title, "text": self.text, "score": self.score}


class TfidfRetriever:
    """Exact lexical retriever over the rules corpus (title + text). Not a neural embedding."""

    def __init__(self, rules: Sequence[Rule]) -> None:
        if len({r.rule_id for r in rules}) != len(rules):
            raise ValueError("rule_id must be unique")
        self.rules: tuple[Rule, ...] = tuple(sorted(rules, key=lambda r: r.rule_id))
        self.corpus_hash = corpus_hash(self.rules)
        counts = [Counter(tokenize(f"{rule.title} {rule.text}")) for rule in self.rules]
        document_frequency: Counter[str] = Counter()
        for terms in counts:
            document_frequency.update(terms.keys())
        n = len(self.rules)
        self.idf: dict[str, float] = {t: math.log((1 + n) / (1 + df)) + 1 for t, df in document_frequency.items()}
        self._unseen_idf = math.log(1 + n) + 1  # the smoothed formula at df = 0
        self._vectors = [self._encode(terms, keep_unseen=False) for terms in counts]

    def _encode(self, counts: Counter[str], *, keep_unseen: bool) -> dict[str, float]:
        weights: dict[str, float] = {}
        for term, count in counts.items():
            idf = self.idf.get(term)
            if idf is None:
                if not keep_unseen:
                    continue
                idf = self._unseen_idf
            weights[term] = (1 + math.log(count)) * idf
        norm = math.sqrt(sum(w * w for w in weights.values()))
        return {t: w / norm for t, w in weights.items()} if norm else {}

    def scores(self, query: str) -> list[tuple[Rule, float]]:
        """Cosine score of every rule for ``query``, best first (ties by ``rule_id``)."""
        query_vector = self._encode(Counter(tokenize(query)), keep_unseen=True)
        scored = [
            (rule, sum(weight * vector.get(term, 0.0) for term, weight in query_vector.items()))
            for rule, vector in zip(self.rules, self._vectors, strict=True)
        ]
        scored.sort(key=lambda item: (-item[1], item[0].rule_id))
        return scored

    def search(self, query: str, k: int = 3) -> list[Hit]:
        """Top-``k`` rules with a positive score."""
        return [
            Hit(rule.rule_id, rule.code, rule.title, rule.text, round(score, 4))
            for rule, score in self.scores(query)[:k]
            if score > 0
        ]

    def has_evidence(self, query: str, k: int = 3) -> tuple[bool, list[Hit]]:
        """``(top score >= EVIDENCE_THRESHOLD, hits)``. False means: answer NO_EVIDENCE."""
        hits = self.search(query, k)
        return (bool(hits) and hits[0].score >= EVIDENCE_THRESHOLD), hits
