"""拍摄计划按匿名会话隔离。只有服务端可恢复检查点。"""

from contextlib import contextmanager
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from openai import OpenAIError
from psycopg import Error
from pydantic import ValidationError

from app.agent.plans import PlanRun, PlanUnavailable
from app.agent.tools.forecast import SceneUnavailable, SnapshotExpired
from app.api.identity import session
from app.core.config import settings
from app.db import plans
from app.schemas.plan import Decision, NewPlan

router = APIRouter(prefix="/plans")


def resources(request: Request):
    if not settings.plans_enabled:
        raise HTTPException(503, "拍摄计划已暂停。")
    return PlanRun(request.app.state.client, request.app.state.chat_model)


@contextmanager
def errors():
    try:
        yield
    except plans.PlanMissing as exc:
        raise HTTPException(404, "计划不存在或已过期。") from exc
    except plans.PlanConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except (SceneUnavailable, SnapshotExpired) as exc:
        raise HTTPException(422, str(exc)) from exc
    except PlanUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except (OpenAIError, Error, ValidationError, TimeoutError) as exc:
        raise HTTPException(503, "计划服务暂不可用，请稍后重试。") from exc


@router.post("")
async def create(body: NewPlan, request: Request, response: Response):
    owner = session(request, response, create=True)
    with errors():
        return await plans.apply_plan(request.app.state.agent_pool, owner, body, resources(request))


@router.get("")
async def recent(request: Request, response: Response):
    owner = session(request, response, create=True)
    with errors():
        return await plans.read_plans(request.app.state.agent_pool, owner)


@router.get("/{plan_id}")
async def read(plan_id: UUID, request: Request, response: Response):
    owner = session(request, response)
    with errors():
        return await plans.read_plans(request.app.state.agent_pool, owner, plan_id)


@router.post("/{plan_id}/actions")
async def act(plan_id: UUID, body: Decision, request: Request, response: Response):
    owner = session(request, response)
    with errors():
        return await plans.apply_plan(
            request.app.state.agent_pool, owner, body, resources(request), plan_id
        )


@router.delete("/{plan_id}", status_code=204)
async def delete(plan_id: UUID, request: Request, response: Response):
    owner = session(request, response)
    with errors():
        await plans.clear_plans(request.app.state.agent_pool, owner, plan_id)


@router.delete("", status_code=204)
async def clear(request: Request, response: Response):
    owner = session(request, response)
    with errors():
        await plans.clear_plans(request.app.state.agent_pool, owner)
