from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Internship
from app.routers.company_common import get_company_access, templates

ALLOWED_WORK_MODES = {"Remote", "On-site", "Hybrid"}

router = APIRouter(prefix="/company", tags=["Company Internships"])


def _parse_optional_date(raw_value: str | None) -> date | None:
    if raw_value is None:
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    return date.fromisoformat(cleaned)


def _validate_internship_payload(
    *,
    title: str,
    description: str,
    eligibility: str,
    requirements: str,
    required_skills: str,
    location: str,
    work_mode: str,
    internship_type: str,
    duration_months: int,
    stipend: Decimal,
    openings: int,
    application_deadline: str,
    start_date: str,
) -> dict:
    cleaned_title = title.strip()
    cleaned_description = description.strip()
    resolved_work_mode = (work_mode or internship_type).strip()

    parsed_deadline = _parse_optional_date(application_deadline)
    parsed_start_date = _parse_optional_date(start_date)

    if (
        not cleaned_title
        or not cleaned_description
        or duration_months < 1
        or openings < 1
        or stipend < 0
        or (resolved_work_mode and resolved_work_mode not in ALLOWED_WORK_MODES)
    ):
        raise ValueError("invalid_values")

    skills = [
        skill.strip()
        for skill in required_skills.split(",")
        if skill.strip()
    ]

    return {
        "title": cleaned_title[:200],
        "description": cleaned_description,
        "eligibility": eligibility.strip() or None,
        "requirements": requirements.strip() or None,
        "required_skills": skills,
        "location": location.strip()[:200] or None,
        "work_mode": resolved_work_mode or None,
        "internship_type": resolved_work_mode or None,
        "duration_months": duration_months,
        "stipend": stipend,
        "openings": openings,
        "application_deadline": parsed_deadline,
        "start_date": parsed_start_date,
    }


@router.get("/internships")
def company_internships(
    request: Request,
    db: Session = Depends(get_db),
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    internships = (
        db.query(Internship)
        .filter(Internship.company_id == company.id)
        .order_by(Internship.created_at.desc())
        .all()
    )

    return templates.TemplateResponse(
        request=request,
        name="company_internships.html",
        context={
            "request": request,
            "user": user,
            "company": company,
            "internships": internships,
        },
    )


@router.get("/internships/new")
def new_internship_page(
    request: Request,
    db: Session = Depends(get_db),
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    if not company.is_approved:
        return RedirectResponse(
            "/company/internships?error=approval_required",
            status_code=303,
        )

    return templates.TemplateResponse(
        request=request,
        name="company_internship_form.html",
        context={
            "request": request,
            "user": user,
            "company": company,
            "internship": None,
            "page_title": "Post an Internship",
            "form_action": "/company/internships/new",
        },
    )


@router.post("/internships/new")
def create_internship(
    request: Request,
    title: str = Form(...),
    description: str = Form(...),
    eligibility: str = Form(""),
    requirements: str = Form(""),
    required_skills: str = Form(""),
    location: str = Form(""),
    work_mode: str = Form(""),
    internship_type: str = Form(""),
    duration_months: int = Form(1),
    stipend: Decimal = Form(0),
    openings: int = Form(1),
    application_deadline: str = Form(""),
    start_date: str = Form(""),
    db: Session = Depends(get_db),
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    _, company = access

    if not company.is_approved:
        return RedirectResponse(
            "/company/internships?error=approval_required",
            status_code=303,
        )

    try:
        fields = _validate_internship_payload(
            title=title,
            description=description,
            eligibility=eligibility,
            requirements=requirements,
            required_skills=required_skills,
            location=location,
            work_mode=work_mode,
            internship_type=internship_type,
            duration_months=duration_months,
            stipend=stipend,
            openings=openings,
            application_deadline=application_deadline,
            start_date=start_date,
        )
    except ValueError:
        return RedirectResponse(
            "/company/internships?error=invalid_values",
            status_code=303,
        )

    internship = Internship(
        company_id=company.id,
        status="open",
        **fields,
    )

    db.add(internship)
    db.commit()

    return RedirectResponse("/company/internships?created=1", status_code=303)


@router.get("/internships/{internship_id}/edit")
def edit_internship_page(
    internship_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    internship = db.query(Internship).filter(
        Internship.id == internship_id,
        Internship.company_id == company.id,
    ).first()

    if not internship:
        return RedirectResponse(
            "/company/internships?error=internship_not_found",
            status_code=303,
        )

    if not company.is_approved:
        return RedirectResponse(
            "/company/internships?error=approval_required",
            status_code=303,
        )

    return templates.TemplateResponse(
        request=request,
        name="company_internship_form.html",
        context={
            "request": request,
            "user": user,
            "company": company,
            "internship": internship,
            "page_title": "Edit Internship",
            "form_action": f"/company/internships/{internship.id}/edit",
        },
    )


@router.post("/internships/{internship_id}/edit")
def update_internship(
    internship_id: int,
    request: Request,
    title: str = Form(...),
    description: str = Form(...),
    eligibility: str = Form(""),
    requirements: str = Form(""),
    required_skills: str = Form(""),
    location: str = Form(""),
    work_mode: str = Form(""),
    internship_type: str = Form(""),
    duration_months: int = Form(1),
    stipend: Decimal = Form(0),
    openings: int = Form(1),
    application_deadline: str = Form(""),
    start_date: str = Form(""),
    db: Session = Depends(get_db),
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    _, company = access

    if not company.is_approved:
        return RedirectResponse(
            "/company/internships?error=approval_required",
            status_code=303,
        )

    internship = db.query(Internship).filter(
        Internship.id == internship_id,
        Internship.company_id == company.id,
    ).first()

    if not internship:
        return RedirectResponse(
            "/company/internships?error=internship_not_found",
            status_code=303,
        )

    try:
        fields = _validate_internship_payload(
            title=title,
            description=description,
            eligibility=eligibility,
            requirements=requirements,
            required_skills=required_skills,
            location=location,
            work_mode=work_mode,
            internship_type=internship_type,
            duration_months=duration_months,
            stipend=stipend,
            openings=openings,
            application_deadline=application_deadline,
            start_date=start_date,
        )
    except ValueError:
        return RedirectResponse(
            "/company/internships?error=invalid_values",
            status_code=303,
        )

    for key, value in fields.items():
        setattr(internship, key, value)

    db.commit()

    return RedirectResponse("/company/internships?updated=1", status_code=303)


@router.post("/internships/{internship_id}/status")
def update_company_internship_status(
    internship_id: int,
    request: Request,
    status: str = Form(...),
    db: Session = Depends(get_db),
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    _, company = access

    if not company.is_approved:
        return RedirectResponse(
            "/company/internships?error=approval_required",
            status_code=303,
        )

    if status not in ("open", "closed"):
        return RedirectResponse(
            "/company/internships?error=invalid_status",
            status_code=303,
        )

    internship = db.query(Internship).filter(
        Internship.id == internship_id,
        Internship.company_id == company.id,
    ).first()

    if not internship:
        return RedirectResponse(
            "/company/internships?error=internship_not_found",
            status_code=303,
        )

    internship.status = status
    db.commit()

    return RedirectResponse("/company/internships?status_updated=1", status_code=303)
