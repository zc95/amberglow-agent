"""地点目录和分区底图都按原始 JSON 生成弱 ETag，压缩版本共享校验值。"""

import gzip
from hashlib import sha256

from fastapi import Request, Response


# raw：已序列化的原始 JSON 字节，压缩前计算校验值。
def encode(raw: bytes) -> tuple[bytes, bytes, str]:
    return raw, gzip.compress(raw, compresslevel=5, mtime=0), f'W/"{sha256(raw).hexdigest()}"'


# request：当前 HTTP 请求，可读取请求头和应用共享状态。
# data：原始 JSON、gzip 压缩版本和共享的弱 ETag。
def cached_response(request: Request, data: tuple[bytes, bytes, str]) -> Response:
    raw, compressed, tag = data
    headers = {"Cache-Control": "private, max-age=86400", "ETag": tag, "Vary": "Accept-Encoding"}
    # 浏览器已有同一版本时只回状态和缓存头，省去重复传输底图或地点目录。
    if tag in request.headers.get("if-none-match", "").split(", "):
        return Response(status_code=304, headers=headers)
    encodings = request.headers.get("accept-encoding", "").lower().split(",")
    if any(item.strip() == "gzip" for item in encodings):
        headers["Content-Encoding"] = "gzip"
        raw = compressed
    return Response(raw, media_type="application/json", headers=headers)
