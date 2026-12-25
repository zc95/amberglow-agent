"""保留聊天请求协议，重构期间不执行旧助手或访问模型。"""

from fastapi import APIRouter, HTTPException
from pydantic import TypeAdapter

from app.core.config import ROOT
from app.domain.astronomy import Period
from app.domain.places import LABELS
from app.schemas.chat import Question, QuestionExample
from app.schemas.forecast import City

router = APIRouter()

# 按配置顺序返回完整题库，客户端固定展示前三条，其余问题在本地换批。
_templates = TypeAdapter(list[QuestionExample]).validate_json(
    (ROOT / "data/chat_examples.json").read_bytes()
)


@router.get("/chat/examples")
async def chat_examples(city: City, period: Period) -> list[QuestionExample]:
    """city 使用预报地点键，period 指定朝霞或晚霞。区县只展示末级名称。"""
    name = LABELS[city].split("·")[-1]
    label = "朝霞" if period == "morning" else "晚霞"
    # 每次生成独立结果，避免不同城市共用同一份已替换的文案。
    return [
        QuestionExample(
            topic=item.topic,
            label=item.label,
            question=item.question.format(city=name, period=label),
        )
        for item in _templates
    ]


@router.post("/chat", status_code=501)
async def chat(body: Question):
    """校验场次引用、问题和历史后，向现有客户端返回明确的不可用提示。"""
    raise HTTPException(status_code=501, detail="拍摄助手正在开发中")
