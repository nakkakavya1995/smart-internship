from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.models import CompanyProfile, User

templates = Jinja2Templates(directory="app/templates")


def get_company_access(request: Request, db: Session):
    user_id = request.session.get("user_id")

    if not user_id:
        return RedirectResponse("/login", status_code=303)

    user = db.query(User).filter(User.id == user_id).first()

    if not user or not user.is_active:
        request.session.clear()
        return RedirectResponse("/login?error=session_expired", status_code=303)

    if user.role != "company":
        return RedirectResponse("/dashboard", status_code=303)

    company = db.query(CompanyProfile).filter(
        CompanyProfile.user_id == user.id
    ).first()

    if not company:
        return RedirectResponse("/dashboard", status_code=303)

    return user, company
