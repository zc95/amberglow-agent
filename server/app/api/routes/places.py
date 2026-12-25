"""城市目录只在首次读取时校验与压缩，后续请求复用结果。"""

from functools import lru_cache

from fastapi import APIRouter, Request, Response
from pydantic import TypeAdapter

from app.api.responses import cached_response, encode
from app.domain.places import catalog
from app.schemas.places import Place

router = APIRouter()


@lru_cache(maxsize=1)
def directory() -> tuple[bytes, bytes, str]:
    # 这里返回自建的压缩响应，需在生成缓存前主动校验每条地点记录。
    schema = TypeAdapter(list[Place])
    raw = schema.dump_json(schema.validate_python(list(catalog())))
    return encode(raw)


# request：当前 HTTP 请求，可读取请求头和应用共享状态。
@router.get("/places", response_model=list[Place], responses={304: {"description": "目录未变更"}})
def places(request: Request) -> Response:
    return cached_response(request, directory())
