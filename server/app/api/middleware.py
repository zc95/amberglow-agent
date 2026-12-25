"""对接口和同源静态资源统一应用访问限制与响应头。"""

import base64
import secrets

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from app.core.config import settings


# request：当前 HTTP 请求，可读取请求头和应用共享状态。
# call_next：将通过检查的请求交给下游处理的回调。
async def protect(request: Request, call_next):
    password = settings.access_password.get_secret_value()
    if password:
        auth = b"Basic " + base64.b64encode(("forecast:" + password).encode())
        if not secrets.compare_digest(request.headers.get("Authorization", "").encode(), auth):
            return Response(
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Forecast", charset="UTF-8"'},
            )
    # 浏览器跨站标记和请求类型用于拦截常见的跨站提交，身份验证由上面的密码检查负责。
    if request.method == "POST":
        if (
            request.headers.get("sec-fetch-site") == "cross-site"
            or request.headers.get("content-type", "").split(";")[0] != "application/json"
        ):
            return JSONResponse({"detail": "仅允许同源 JSON 请求"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
    )
    return response
