"""生成待确认的预报切换建议。工具本身不会切换页面或请求目标城市的天气。"""

from datetime import datetime, timedelta
from uuid import uuid4

from pydantic import Field

from app.agent.tools import ToolContext
from app.agent.tools.forecast import ForecastArgs
from app.domain.astronomy import TZ
from app.domain.forecast import MODELS, solar_event
from app.domain.places import AREA_NAMES, LABELS, city_key


class SwitchForecastArgs(ForecastArgs):
    city: str | None = Field(
        None,
        min_length=1,
        max_length=50,
        description="目标地名，未指定则省略。重名区县用上级城市·区县名",
    )


def propose_switch(ctx: ToolContext, args: SwitchForecastArgs) -> dict:
    key = ctx.snap.city
    if args.city is not None:
        name = args.city.strip()
        matches = AREA_NAMES.get(name, set())
        if len(matches) > 1:
            options = sorted({LABELS[k] for k in matches})
            return {"error": "有多个同名地点，请先确认所属城市。", "options": options}
        try:
            key = city_key(name)
        except ValueError:
            choices = [k for k, label in LABELS.items() if label == name]
            if len(choices) != 1:
                return {"error": "未找到唯一地点，请确认城市或区县全名。"}
            key = choices[0]

    # 各地日出日落不同，目标地的结束时间不能套用当前城市的快照。
    now = datetime.now(TZ)
    if args.day not in (now.date(), now.date() + timedelta(days=1)):
        return {"error": "仅支持切换到今天或明天的场次。"}
    end = solar_event(key, args.day, args.period).end
    if end <= now:
        return {"error": "目标场次已结束，请选择其他场次。"}
    # 先把城市别名解析成地点键，再与本轮提问携带的页面选择比较。
    current = ctx.scene
    if key == ctx.snap.city and args.day == current.day and args.period == current.period:
        if args.forecast_model == current.forecast_model:
            return {"city": LABELS[key], "status": "当前已是目标预报，无需切换"}
        return {"city": LABELS[key], "status": "仅切换模式请使用页面顶部的模式选项"}
    return {
        "city": LABELS[key],
        "status": "待用户确认",
        "target": {
            **args.model_dump(mode="json", exclude={"city"}),
            "city": key,
            "end": end.isoformat(),
        },
    }


def switch_detail(data: dict) -> str:
    if "target" not in data:
        return data["status"]
    target = data["target"]
    period = "朝霞" if target["period"] == "morning" else "晚霞"
    return f"{data['city']} · {target['day']} {period} · {target['forecast_model']}"


def page_action(ctx: ToolContext) -> dict | None:
    # 明确的切换请求优先，目标不明确时也不附加其他建议。
    requests = [
        data for (name, _), data in ctx.results.items() if name == "propose_forecast_switch"
    ]
    if requests:
        targets = [data["target"] for data in requests if "target" in data]
        if len(targets) != 1:
            return None
        return {"name": "switch_forecast", "id": str(uuid4()), "target": targets[0]}

    # 只比较本轮实际查到的当前场次，使用与主卡一致的整数指数。缺测不能当作零。
    scene = ctx.scene
    scores = {
        data["forecast_model"]: data["glow_index"]
        for (name, _), data in ctx.results.items()
        if name == "get_forecast"
        and data.get("day") == scene.day.isoformat()
        and data.get("period") == scene.period
        and data.get("glow_index") is not None
    }
    if scores.keys() != MODELS.keys():
        return None
    best = max(scores, key=scores.get)
    if scores[best] <= scores[scene.forecast_model]:
        return None
    event = next(e for e in ctx.snap.events if e.day == scene.day and e.period == scene.period)
    if event.end <= datetime.now(TZ):
        return None
    return {
        "name": "switch_forecast",
        "id": str(uuid4()),
        "target": {
            "city": ctx.snap.city,
            "day": scene.day.isoformat(),
            "period": scene.period,
            "forecast_model": best,
            "end": event.end.isoformat(),
        },
        "glow": scores,
    }
