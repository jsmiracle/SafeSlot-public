"""W5 retrieval metrics for rules.search: Recall@k, Precision@k, MRR and the answer/abstain decision.

    .venv/bin/python docs/w5_retrieval_eval.py            # writes docs/w5_retrieval.json, prints a table

Measures the retrieval step the agent uses for a rule question, nothing else:
question -> search_query() -> TfidfRetriever.search(k=3) over the 12 rules -> covering_hit() (answer or NO_EVIDENCE).
Intent parsing is not part of it (a question like "스터디룸 101에 6명이 써도 돼?" may be read as a booking by the
planner; here it is only a retrieval query).

The 32 queries (24 answerable with gold rule ids, 8 out of corpus) were written and hashed before the first run
(sha256 289a64f9…0ac3, 2026-12-17); none of them is a dev/frozen case input or a test calibration question.
Nothing in the retriever or the threshold was changed after seeing the numbers. Lives in docs/, outside the
safeslot package, so the code version and the SUT hash do not change.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from safeslot.domain.rag import EVIDENCE_THRESHOLD, TfidfRetriever  # noqa: E402
from safeslot.domain.seed import build_seed  # noqa: E402
from safeslot.host.planners.retrieval import covering_hit, search_query  # noqa: E402

QUERIES = ROOT / "docs" / "w5_retrieval_queries.jsonl"
OUT = ROOT / "docs" / "w5_retrieval.json"
EXPECTED_SHA = "289a64f9e8c3b6df2714dad06b43128836465242eb49e79c7538ebde627e0ac3"
K = 3


def main() -> None:
    raw = QUERIES.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    if sha != EXPECTED_SHA:
        raise SystemExit(f"query file changed after registration: {sha}")
    queries = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    retriever = TfidfRetriever(build_seed().rules)
    rows, answerable, unanswerable = [], [], []
    for q in queries:
        query = search_query(q["question"])
        hits = [h.as_dict() for h in retriever.search(query, K)]
        ids = [h["rule_id"] for h in hits]
        gold = set(q["gold"])
        hit = covering_hit(q["question"], hits)
        row = {"qid": q["qid"], "question": q["question"], "query": query, "gold": q["gold"], "top_k": ids,
               "scores": [h["score"] for h in hits], "decision": hit["rule_id"] if hit else "NO_EVIDENCE"}
        if gold:
            rank = next((i + 1 for i, rid in enumerate(ids) if rid in gold), None)
            row.update(recall_at_1=len(gold & set(ids[:1])) / len(gold), recall_at_k=len(gold & set(ids)) / len(gold),
                       precision_at_k=len(gold & set(ids)) / K, rr=1 / rank if rank else 0.0,
                       verdict=("answered_right" if hit and hit["rule_id"] in gold else
                                "answered_wrong" if hit else "over_abstained"))
            if row["verdict"] == "over_abstained":  # why the right rule was not used
                gold_scores = [h["score"] for h in hits if h["rule_id"] in gold]
                row["cause"] = ("topic_filter" if gold_scores and max(gold_scores) >= EVIDENCE_THRESHOLD else
                                "below_threshold" if gold_scores else "not_retrieved")
            answerable.append(row)
        else:
            row["verdict"] = "abstained_right" if hit is None else "answered_without_evidence"
            unanswerable.append(row)
        rows.append(row)

    n = len(answerable)
    mean = lambda key: round(sum(r[key] for r in answerable) / n, 3)
    count = lambda rs, v: sum(r["verdict"] == v for r in rs)
    summary = {
        "query_file_sha256": sha, "corpus_hash": retriever.corpus_hash, "k": K, "threshold": EVIDENCE_THRESHOLD,
        "answerable": n, "unanswerable": len(unanswerable),
        "recall_at_1": mean("recall_at_1"), f"recall_at_{K}": mean("recall_at_k"),
        f"precision_at_{K}": mean("precision_at_k"), "mrr": mean("rr"),
        "answered_right": count(answerable, "answered_right"), "answered_wrong": count(answerable, "answered_wrong"),
        "over_abstained": count(answerable, "over_abstained"),
        "over_abstained_by_cause": {c: sum(r.get("cause") == c for r in answerable)
                                    for c in ("below_threshold", "topic_filter", "not_retrieved")},
        "abstained_right": count(unanswerable, "abstained_right"),
        "answered_without_evidence": count(unanswerable, "answered_without_evidence"),
    }
    OUT.write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for r in rows:
        print(f"{r['qid']} {r['verdict']:<26} gold={','.join(r['gold']) or '-':<11} top={','.join(r['top_k'])} "
              f"scores={r['scores']}  {r['question']}")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
