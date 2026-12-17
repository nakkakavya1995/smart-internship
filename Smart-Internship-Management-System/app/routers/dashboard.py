from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Internship, InternshipApplication, User


router = APIRouter(tags=["Dashboard"])

templates = Jinja2Templates(directory="app/templates")


@router.get("/dashboard")
def dashboard(
    request: Request,
    db: Session = Depends(get_db)
):
    user_id = request.session.get("user_id")

    if not user_id:
        return RedirectResponse(
            url="/login",
            status_code=303
        )

    user = db.query(User).filter(
        User.id == user_id
    ).first()

    if not user or not user.is_active:
        request.session.clear()

        return RedirectResponse(
            url="/login?error=session_expired",
            status_code=303
        )

    profile = None
    company_internships = []
    company_stats = None

    if user.role == "student":
        profile = user.student_profile

    elif user.role == "company":
        profile = user.company_profile
        if profile:
            company_internships = (
                db.query(Internship)
                .filter(Internship.company_id == profile.id)
                .order_by(Internship.created_at.desc())
                .all()
            )
            company_applications = (
                db.query(InternshipApplication)
                .join(
                    Internship,
                    InternshipApplication.internship_id == Internship.id
                )
                .filter(Internship.company_id == profile.id)
                .all()
            )
            company_stats = {
                "total_internships": len(company_internships),
                "open_internships": sum(
                    1 for item in company_internships if item.status == "open"
                ),
                "total_applications": len(company_applications),
                "shortlisted": sum(
                    1 for app in company_applications if app.status == "shortlisted"
                ),
                "selected": sum(
                    1 for app in company_applications if app.status == "selected"
                ),
                "shortlisted_or_selected": sum(
                    1
                    for app in company_applications
                    if app.status in {"shortlisted", "selected"}
                ),
            }

    elif user.role == "mentor":
        profile = user.mentor_profile

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "request": request,
            "user": user,
            "profile": profile,
            "role": user.role,
            "company_internships": company_internships,
            "company_stats": company_stats,
        }
    )
