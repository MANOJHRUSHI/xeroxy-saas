from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.subscriptions import PublicPlanResponse
from app.services.subscription_service import list_active_plans

router = APIRouter(tags=["Plans"])


@router.get("/plans", response_model=list[PublicPlanResponse])
def get_public_plans(db: Session = Depends(get_db)) -> list[PublicPlanResponse]:
    return list_active_plans(db)
