"""拍摄助手的提问示例和聊天占位路由。"""

import json

from fastapi import APIRouter, HTTPException

from app.core.config import ROOT

router = APIRouter()

# 启动时读取固定题库，所有城市和场次共用。
_examples = json.loads((ROOT / "data/chat_examples.json").read_text(encoding="utf-8"))


# 一次返回全部示例，前端在本地换一批，无需再次请求。
@router.get("/chat/examples")
async def chat_examples() -> list[dict[str, str]]:
    return _examples


# 保留前端调用入口，暂不处理提问。
@router.post("/chat")
async def chat():
    raise HTTPException(status_code=501, detail="拍摄助手正在开发中")
