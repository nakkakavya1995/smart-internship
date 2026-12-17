from fastapi import APIRouter

from app.routers import (
    company_applications,
    company_internships,
    company_profile,
)
from app.routers.company_common import get_company_access

router = APIRouter()
router.include_router(company_profile.router)
router.include_router(company_internships.router)
router.include_router(company_applications.router)

__all__ = ["router", "get_company_access"]
