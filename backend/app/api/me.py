from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import ActorDep
from app.auth.actor import Role

router = APIRouter(tags=["identity"])


class MeView(BaseModel):
    subject: str
    roles: list[Role]


@router.get("/me", response_model=MeView)
async def me(actor: ActorDep) -> MeView:
    """The authenticated identity and roles, as the API sees them (used by the UI)."""
    return MeView(subject=actor.subject, roles=sorted(actor.roles))
