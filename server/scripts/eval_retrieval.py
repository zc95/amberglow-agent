"""离线比较固定旧版结果、各路召回与最终证据。只评检索，不调用生成模型。"""

import argparse
import json
from time import perf_counter

import numpy as np

from app.core.config import ROOT
from app.rag.knowledge import index


# 期望卡片排在第一、第二、第三时分别计 1、1/2、1/3 分，未进入前三计 0。
def reciprocal(ids, expected):
    return next((1 / rank for rank, key in enumerate(ids[:3], 1) if key in expected), 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="检查固定样本的质量下限")
    args = parser.parse_args()
    engine = index()
    # 固定回归集决定检查是否通过，改写问法集单独报告，便于观察对陌生表述的适应性。
    for filename in ("retrieval", "paraphrases"):
        print(filename)
        evaluate(engine, filename, args.check and filename == "retrieval")


def evaluate(engine, filename, check):
    cases = [
        json.loads(line) for line in (ROOT / "evals" / f"{filename}.jsonl").read_text().splitlines()
    ]
    positives = sum(bool(case["ids"]) for case in cases)
    negatives = len(cases) - positives
    ids = [card["id"] for card in engine.cards]
    scores = {name: [] for name in ("legacy", "BM25", "BGE", "RRF", "final")}
    if "legacy" not in cases[0]:
        del scores["legacy"]
    false_hits = dict.fromkeys(scores, 0)
    times = []
    for case in cases:
        q, expected = case["q"], case["ids"]
        if not set(expected).issubset(ids):
            raise ValueError(f"样本引用未知知识卡 {q}")
        start = perf_counter()
        candidates = engine.recall(q)
        recalled = perf_counter()
        hits = engine.rerank(q, candidates)
        times.append([(recalled - start) * 1000, (perf_counter() - start) * 1000])
        ranks = {
            **({"legacy": case["legacy"]} if "legacy" in case else {}),
            "BM25": [ids[i] for i in candidates.sparse],
            "BGE": [ids[i] for i in candidates.dense],
            "RRF": [ids[i] for i in candidates.fused],
            "final": [hit.card["id"] for hit in hits],
        }
        for name, ranking in ranks.items():
            if expected:
                scores[name].append(reciprocal(ranking, expected))
            else:
                false_hits[name] += bool(ranking)
        if (expected and scores["final"][-1] != 1) or (not expected and hits):
            print(q, "预期", expected, "融合", ranks["RRF"], "最终", ranks["final"])
    print(f"正例 {positives} 负例 {negatives}")
    print("阶段    Top1   Hit@3  MRR@3  负例误召")
    for name, values in scores.items():
        print(
            f"{name:7} {values.count(1):4} {sum(v > 0 for v in values):6} {np.mean(values):7.3f} {false_hits[name]:6}"
        )
    for label, pair in zip(("P50", "P95"), np.percentile(times, [50, 95], axis=0), strict=True):
        print(f"{label} 召回 {pair[0]:.1f} ms 含重排 {pair[1]:.1f} ms")
    # 正例衡量首条结果是否正确，负例检查无关问题会不会被错误配上证据。
    if check and (
        positives < 24
        or negatives < 8
        or scores["final"].count(1) / positives < 0.75
        or false_hits["final"]
    ):
        raise SystemExit("检索回归未通过")


if __name__ == "__main__":
    main()
