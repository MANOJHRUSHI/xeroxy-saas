from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.jobs import PublicPricingResponse, PublicShopResponse
from app.services.job_service import resolve_public_shop

router = APIRouter(prefix="/shops", tags=["Public Shops"])


@router.get("/{shop_code}", response_model=PublicShopResponse)
def get_public_shop(
    shop_code: str,
    db: Session = Depends(get_db),
) -> PublicShopResponse:
    shop, pricing = resolve_public_shop(db, shop_code)
    return PublicShopResponse(
        shop_code=shop.shop_code,
        name=shop.name,
        is_active=shop.is_active,
        supports_a3=shop.supports_a3,
        supports_color=shop.supports_color,
        supports_duplex=shop.supports_duplex,
        pricing=PublicPricingResponse.model_validate(pricing),
    )
