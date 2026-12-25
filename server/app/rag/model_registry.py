"""固定模型版本。仅安装命令可访问模型仓库，服务进程只读本地文件。"""

import hashlib
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from app.core.config import ROOT

MODEL_DIR = ROOT.parent / ".cache" / "models"
ENCODER = "bge-small-zh-v1.5"
RERANKER = "bge-reranker-base"
ONNX = "onnx/model_quantized.onnx"
MANIFEST = {
    ENCODER: (
        "75c43b069aac4d136ba6bc1122f995fedcfd2781",
        {
            "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
            ONNX: "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
        },
    ),
    RERANKER: (
        "280bcc27a84e0b898c251e06fddb25171bd9b101",
        {
            "tokenizer.json": "48564c5c7d3fa64d85d95e65414a542385f88b0f128fd8d4163fd7a57f2be05c",
            ONNX: "dd98f3e67837d23210a6b7550c08cced4f61845b940ac45be3565840a10f3244",
        },
    ),
}


# path：本地模型资源的目标路径。
# expected：清单中记录的预期文件摘要。
def verified(path: Path, expected: str) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


# url：模型资源的下载地址。
# path：本地模型资源的目标路径。
# expected：清单中记录的预期文件摘要。
def download(url: str, path: Path, expected: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    # 先写同目录的临时文件，校验通过后再替换目标，避免加载半个模型。
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            with httpx.stream("GET", url, follow_redirects=True, timeout=90) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes(256 * 1024):
                    out.write(chunk)
            out.flush()
            if not verified(temp, expected):
                raise ValueError(f"文件校验失败 {path.name}")
            temp.chmod(0o644)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


# fetch：是否允许下载缺失或校验不通过的资源。
def prepare(*, fetch: bool = False):
    for name, (revision, files) in MANIFEST.items():
        for file, digest in files.items():
            path = MODEL_DIR / name / Path(file).name
            if verified(path, digest):
                continue
            # 服务启动只允许验证已有文件，下载行为留给显式安装命令。
            if not fetch:
                raise RuntimeError(f"{name}/{file} 缺失或已改变，请执行 make models")
            url = f"https://huggingface.co/Xenova/{name}/resolve/{revision}/{file}"
            print(f"获取 {name}/{file}", flush=True)
            for attempt in range(3):
                try:
                    download(url, path, digest)
                    break
                except (ValueError, httpx.HTTPError):
                    if attempt == 2:
                        raise
                    time.sleep(2**attempt)


if __name__ == "__main__":
    prepare(fetch=True)
    print("BGE 模型和分词器校验通过")
