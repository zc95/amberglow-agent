"""检查 POST 请求来源和类型，为接口和同源静态资源设置响应头。"""

from fastapi import Request
from fastapi.responses import JSONResponse


# request：当前 HTTP 请求，可读取请求头和应用共享状态。
# call_next：将通过检查的请求交给下游处理的回调。
async def protect(request: Request, call_next):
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
