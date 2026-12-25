"""BGE 双编码器和交叉编码器，使用 ONNX Runtime CPU 推理。"""

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from app.rag.model_registry import ENCODER, MODEL_DIR, RERANKER


class Session:
    # name：本地模型目录名，用于选择分词器和推理会话。
    def __init__(self, name: str):
        directory = MODEL_DIR / name
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        pad = "[PAD]" if name == ENCODER else "<pad>"
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id(pad), pad_token=pad)
        self.tokenizer.enable_truncation(max_length=512)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.model = ort.InferenceSession(
            str(directory / "model_quantized.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self.inputs = [item.name for item in self.model.get_inputs()]

    # texts：一批单文本或问句与段落组成的文本对。
    def run(self, texts: list[str] | list[tuple[str, str]]) -> np.ndarray:
        tokens = self.tokenizer.encode_batch(texts)
        fields = {
            "input_ids": "ids",
            "attention_mask": "attention_mask",
            "token_type_ids": "type_ids",
        }
        feed = {
            name: np.asarray([getattr(t, fields[name]) for t in tokens], dtype=np.int64)
            for name in self.inputs
        }
        output = self.model.run(None, feed)[0]
        if not np.isfinite(output).all():
            raise ValueError("模型输出含无效值")
        return output


class BGE:
    def __init__(self):
        self.encoder = Session(ENCODER)
        self.cross = Session(RERANKER)

    # texts：按输入顺序组成的文本批次。
    def embed(self, texts: list[str]) -> np.ndarray:
        # 取 [CLS] 表示，L2 归一化后用内积计算余弦相似度。
        vectors = self.encoder.run(texts)[:, 0, :]
        return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)

    # text：要编码成向量的查询文本。
    def query(self, text: str) -> np.ndarray:
        # 查询端添加检索任务指令，文档端直接编码原文。两端的向量维度必须一致。
        return self.embed(["为这个句子生成表示以用于检索相关文章：" + text])[0]

    # text：与候选段落共同输入交叉编码器的问题。
    # passages：与同一问句逐一配对的候选段落。
    def rerank(self, text: str, passages: list[str]) -> np.ndarray:
        # 交叉编码器联合读取问题与段落，输出仅表示相关性。
        logits = self.cross.run([(text, p) for p in passages]).reshape(-1)
        # 压缩极端分值以避免指数溢出。这个分数用于排序，不能当成答案正确率。
        return 1 / (1 + np.exp(-np.clip(logits, -60, 60)))
