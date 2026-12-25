"""知识卡级双路召回、倒数排名融合和联合重排。"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from threading import BoundedSemaphore

import jieba
import numpy as np

from app.domain.photography import relevant_practice
from app.rag.bge import BGE

# 每路召回、融合后重排、最终提供给助手的候选数量分别受三个上限约束。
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

    # texts：按输入顺序组成的文本批次。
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
        # k1 控制重复出现同一词的收益，b 控制文档长度对得分的影响。
        k1, b = 1.5, 0.75
        self.weights = {}
        for term, entries in postings.items():
            # df 统计含有该词的卡片数。越少卡片包含它，命中时越能区分主题。
            df = len(entries)
            idf = math.log1p((len(texts) - df + 0.5) / (df + 0.5))
            self.weights[term] = [
                (i, idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * lengths[i] / avg)))
                for i, tf in entries
            ]

    # text：待分词的知识卡或问句。
    def tokens(self, text: str) -> list[str]:
        return [
            token
            for token in self.segmenter.cut_for_search(text.casefold(), HMM=False)
            if re.fullmatch(r"[a-z0-9]+|[一-鿿]{2,}", token)
        ]

    # query：用于检索或检查资料相关性的问句。
    def rank(self, query: str) -> list[int]:
        scores = Counter()
        for word in sorted(set(self.tokens(query))):
            for index, weight in self.weights.get(word, ()):
                scores[index] += weight
        return [index for index, _ in scores.most_common(BRANCH_K)]


# rankings：各路按相关性降序排列的文档下标列表。
def fuse(*rankings: list[int]) -> list[int]:
    """RRF 避免将余弦值和 BM25 原始分数放在同一标尺上。"""
    scores = Counter()
    for ranking in rankings:
        # 同一张卡在两份榜单上分别累加，靠前且被两路同时命中的卡更容易进入重排。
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
    # cards：按索引行号排列的知识卡，编号必须唯一。
    # model：为编码和重排提供推理能力的本地模型。
    def __init__(self, cards: list[dict], model: BGE):
        if not cards or len({c["id"] for c in cards}) != len(cards):
            raise ValueError("知识卡缺失或编号重复")
        self.cards = cards
        self.model = model
        # 保存两种文本视图，完整资料用于判断答案，标题与常见问法用于辨别意图。
        self.passages = [" ".join((c["title"], c["questions"], c["answer"])) for c in cards]
        self.intents = [c["title"] + " " + c["questions"] for c in cards]
        self.lexical = BM25(self.passages)
        # 小型知识库做全量精确向量搜索，索引与卡片在同一进程中一起替换。
        self.vectors = np.vstack(
            [model.embed(self.passages[i : i + 16]) for i in range(0, len(cards), 16)]
        )
        self.vectors.flags.writeable = False
        # 限制同时进入推理区的线程数，避免并发请求各自占满 CPU。
        self.slot = BoundedSemaphore(1)

    # query：用于检索或检查资料相关性的问句。
    def recall(self, query: str) -> Candidates:
        with self.slot:
            # 矩阵每行对应一张卡，乘以查询向量后得到所有卡的相似度，行号贯穿两路召回。
            similarities = self.vectors @ self.model.query(query)
            sparse = self.lexical.rank(query)
        # 相似度取负后按升序排列，即最相近者在前。稳定排序让同分时保留原始顺序。
        dense = np.argsort(-similarities, kind="stable")[:BRANCH_K].tolist()
        fused = fuse(dense, sparse)
        return Candidates(dense, sparse, fused, {i: float(similarities[i]) for i in fused})

    # query：用于检索或检查资料相关性的问句。
    # candidates：召回阶段保留的融合排名和余弦相似度。
    def rerank(self, query: str, candidates: Candidates) -> list[Hit]:
        if not candidates.fused:
            return []
        with self.slot:
            # 全文侧重能否回答，短问法补充提问意图，减少长回答中的旁支干扰。
            full = self.model.rerank(query, [self.passages[i] for i in candidates.fused])
            intent = self.model.rerank(query, [self.intents[i] for i in candidates.fused])
            scores = (2 * full + intent) / 3
        # 把评分重新关联到原始卡片下标，严格检查长度，防止模型漏返回时悄悄错配。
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
