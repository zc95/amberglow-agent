"""知识卡级双路召回、倒数排名融合和联合重排。"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from threading import BoundedSemaphore

import jieba
import numpy as np

from app.infra.bge import BGE
from app.services.photography import relevant_practice

BRANCH_K = 8
RERANK_K = 8
TOP_K = 3
# 在开发集比较误召与漏召后选取。重排分数未经概率校准。
MIN_RELEVANCE = 0.35
CONSENSUS_RELEVANCE = 0.10
MIN_COSINE = 0.50
RRF_CONSTANT = 60


class BM25:
    """倒排表只访问实际命中的词项，文档长度使用分词后的词数。"""

    def __init__(self, texts: list[str]):
        self.segmenter = jieba.Tokenizer()
        for word in (
            "火烧云",
            "低云",
            "中云",
            "高云",
            "光路",
            "蓝调",
            "水晶天",
            "气溶胶",
            "光板天",
        ):
            self.segmenter.add_word(word)
        postings = defaultdict(list)
        lengths = []
        for i, text in enumerate(texts):
            tokens = self.tokens(text)
            lengths.append(len(tokens))
            for word, tf in Counter(tokens).items():
                postings[word].append((i, tf))
        avg = sum(lengths) / len(texts)
        k1, b = 1.5, 0.75
        self.weights = {}
        for term, entries in postings.items():
            df = len(entries)
            idf = math.log1p((len(texts) - df + 0.5) / (df + 0.5))
            self.weights[term] = [
                (i, idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * lengths[i] / avg)))
                for i, tf in entries
            ]

    def tokens(self, text: str) -> list[str]:
        return [
            token
            for token in self.segmenter.cut_for_search(text.casefold(), HMM=False)
            if re.fullmatch(r"[a-z0-9]+|[一-鿿]{2,}", token)
        ]

    def rank(self, query: str) -> list[int]:
        scores = Counter()
        for word in sorted(set(self.tokens(query))):
            for index, weight in self.weights.get(word, ()):
                scores[index] += weight
        return [index for index, _ in scores.most_common(BRANCH_K)]


def fuse(*rankings: list[int]) -> list[int]:
    """RRF 避免将余弦值和 BM25 原始分数放在同一标尺上。"""
    scores = Counter()
    for ranking in rankings:
        for rank, index in enumerate(ranking, 1):
            scores[index] += 1 / (RRF_CONSTANT + rank)
    return [index for index, _ in scores.most_common(RERANK_K)]


@dataclass(frozen=True)
class Candidates:
    dense: list[int]
    sparse: list[int]
    fused: list[int]
    cosine: dict[int, float]


@dataclass(frozen=True)
class Hit:
    card: dict
    relevance: float


class HybridIndex:
    def __init__(self, cards: list[dict], model: BGE):
        if not cards or len({c["id"] for c in cards}) != len(cards):
            raise ValueError("知识卡缺失或编号重复")
        self.cards = cards
        self.model = model
        self.passages = [" ".join((c["title"], c["questions"], c["answer"])) for c in cards]
        self.intents = [c["title"] + " " + c["questions"] for c in cards]
        self.lexical = BM25(self.passages)
        # 小型知识库做全量精确向量搜索，索引与卡片在同一进程中一起替换。
        self.vectors = np.vstack(
            [model.embed(self.passages[i : i + 16]) for i in range(0, len(cards), 16)]
        )
        self.vectors.flags.writeable = False
        self.slot = BoundedSemaphore(1)

    def recall(self, query: str) -> Candidates:
        with self.slot:
            similarities = self.vectors @ self.model.query(query)
            sparse = self.lexical.rank(query)
        dense = np.argsort(-similarities, kind="stable")[:BRANCH_K].tolist()
        fused = fuse(dense, sparse)
        return Candidates(dense, sparse, fused, {i: float(similarities[i]) for i in fused})

    def rerank(self, query: str, candidates: Candidates) -> list[Hit]:
        if not candidates.fused:
            return []
        with self.slot:
            # 全文侧重能否回答，短问法补充提问意图，减少长回答中的旁支干扰。
            full = self.model.rerank(query, [self.passages[i] for i in candidates.fused])
            intent = self.model.rerank(query, [self.intents[i] for i in candidates.fused])
            scores = (2 * full + intent) / 3
        pairs = zip(candidates.fused, scores, strict=True)
        return [
            Hit(self.cards[i], float(score))
            for i, score in sorted(pairs, key=lambda pair: -pair[1])
            if relevant_practice(self.cards[i]["id"], query)
            and (
                score >= MIN_RELEVANCE
                or (
                    # 边缘分数仅接受融合第一且向量相似度较高的卡片。
                    i == candidates.fused[0]
                    and candidates.cosine[i] >= MIN_COSINE
                    and score >= CONSENSUS_RELEVANCE
                )
            )
        ][:TOP_K]
