"""计划和聊天共用不可预测的匿名身份，只将摘要用作存储键。"""

import hashlib
import re
import secrets

from fastapi import HTTPException, Request, Response

from app.core.config import settings

SECURE = settings.environment == "production"
COOKIE = "__Host-amberglow-plan" if SECURE else "amberglow-plan"


def same_origin(request: Request):
    scheme = "https" if SECURE else request.url.scheme
    origin = request.headers.get("origin")
    return request.headers.get("sec-fetch-site") in (None, "same-origin") and (
        origin == f"{scheme}://{request.url.netloc}"
        or (
            origin is None
            and (not SECURE or request.headers.get("sec-fetch-site") == "same-origin")
        )
    )


def session(request: Request, response: Response, *, create=False) -> str:
    if request.app.state.agent_pool is None:
        raise HTTPException(503, "拍摄计划需要 PostgreSQL。")
    if not same_origin(request):
        raise HTTPException(403, "仅允许同源访问助手。")
    token = request.cookies.get(COOKIE, "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        if not create:
            raise HTTPException(404, "会话不存在或已过期。")
        token = secrets.token_urlsafe(32)
    if create:
        response.set_cookie(
            COOKIE, token, max_age=30 * 86400, secure=SECURE, httponly=True, samesite="strict"
        )
    response.headers["Cache-Control"] = "no-store"
    return hashlib.sha256(token.encode()).hexdigest()
