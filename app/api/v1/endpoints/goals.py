from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, status

from app.api.deps import CurrentUser, GoalSvc
from app.models.goal import Goal
from app.schemas.goal import GoalIn, GoalOut
from app.services.errors import Invalid, NotFound

router = APIRouter()


@router.get("/", response_model=list[GoalOut])
async def list_goals(user: CurrentUser, service: GoalSvc):
    """Your goals, reached or not, in the order you set them."""
    return await service.list(user.id)


@router.put("/{goal_id}", response_model=GoalOut, responses={201: {"description": "Created"}})
async def put_goal(goal_id: UUID, data: GoalIn, user: CurrentUser, service: GoalSvc, response: Response) -> Goal:
    """Create or replace a goal by its client-generated id. Safe to retry; a
    reached goal stays reached even if a client sends it without the date."""
    try:
        goal, created = await service.upsert(user.id, goal_id, data)
    except NotFound:
        raise HTTPException(status_code=404, detail="Goal not found") from None
    except Invalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if created:
        response.status_code = status.HTTP_201_CREATED
    return goal


@router.delete("/{goal_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_goal(goal_id: UUID, user: CurrentUser, service: GoalSvc) -> None:
    """Idempotent."""
    await service.delete(user.id, goal_id)
