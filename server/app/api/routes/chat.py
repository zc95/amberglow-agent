"""拍摄助手的占位路由。"""

from fastapi import APIRouter, HTTPException

router = APIRouter()


# 保留前端调用入口，暂不处理提问。
@router.post("/chat")
async def chat():
    raise HTTPException(status_code=501, detail="拍摄助手正在开发中")
