from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import (
    CompanyProfile,
    Internship,
    InternshipApplication,
    MentorAssignment,
    MentorProfile,
    Resume,
    StudentProfile,
    User,
)
from app.services.skill_match_service import analyze_resume_skill_match

MAX_LOGO_SIZE = min(settings.MAX_UPLOAD_SIZE, 5 * 1024 * 1024)
ALLOWED_LOGO_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_WORK_MODES = {"Remote", "On-site", "Hybrid"}

router = APIRouter(prefix="/company", tags=["Company"])

templates = Jinja2Templates(directory="app/templates")


def get_company_access(request: Request, db: Session):
    user_id = request.session.get("user_id")

    if not user_id:
        return RedirectResponse("/login", status_code=303)

    user = db.query(User).filter(
        User.id == user_id
    ).first()

    if not user or not user.is_active:
        request.session.clear()
        return RedirectResponse(
            "/login?error=session_expired",
            status_code=303
        )

    if user.role != "company":
        return RedirectResponse("/dashboard", status_code=303)

    company = db.query(CompanyProfile).filter(
        CompanyProfile.user_id == user.id
    ).first()

    if not company:
        return RedirectResponse("/dashboard", status_code=303)

    return user, company


def _is_valid_logo_bytes(extension: str, content: bytes) -> bool:
    if extension == ".png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if extension in {".jpg", ".jpeg"}:
        return content.startswith(b"\xff\xd8\xff")
    if extension == ".webp":
        return (
            len(content) >= 12
            and content[:4] == b"RIFF"
            and content[8:12] == b"WEBP"
        )
    return False


def _delete_company_logo_file(company: CompanyProfile) -> None:
    if not company.logo_path:
        return
    logo_dir = (
        settings.UPLOAD_DIR / "company_logos" / str(company.id)
    ).resolve()
    existing_path = Path(company.logo_path).resolve()
    if existing_path.is_relative_to(logo_dir) and existing_path.is_file():
        existing_path.unlink(missing_ok=True)


def _normalize_website(website: str) -> str | None:
    cleaned = website.strip()
    if not cleaned:
        return None
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    if len(cleaned) > 500 or " " in cleaned or "." not in cleaned:
        raise ValueError("Invalid website")
    return cleaned


def _parse_optional_date(raw_value: str | None) -> date | None:
    if raw_value is None:
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    return date.fromisoformat(cleaned)


@router.get("/profile")
def company_profile_page(
    request: Request,
    db: Session = Depends(get_db)
):
    access = get_company_access(request, db)

    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    return templates.TemplateResponse(
        request=request,
        name="company_profile.html",
        context={
            "request": request,
            "user": user,
            "company": company,
        }
    )


@router.post("/profile")
def update_company_profile(
    request: Request,
    company_name: str = Form(...),
    industry: str = Form(""),
    description: str = Form(""),
    website: str = Form(""),
    location: str = Form(""),
    company_size: str = Form(""),
    contact_email: str = Form(""),
    contact_phone: str = Form(""),
    hr_name: str = Form(""),
    hr_email: str = Form(""),
    hr_phone: str = Form(""),
    remove_logo: bool = Form(False),
    logo: UploadFile | None = File(None),
    db: Session = Depends(get_db)
):
    access = get_company_access(request, db)

    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    cleaned_name = company_name.strip()
    if not cleaned_name or len(cleaned_name) > 200:
        return RedirectResponse(
            "/company/profile?error=invalid_company_name",
            status_code=303
        )

    cleaned_contact_email = contact_email.strip().lower()
    if cleaned_contact_email and (
        "@" not in cleaned_contact_email or len(cleaned_contact_email) > 255
    ):
        return RedirectResponse(
            "/company/profile?error=invalid_email",
            status_code=303
        )

    cleaned_hr_email = hr_email.strip().lower()
    if cleaned_hr_email and (
        "@" not in cleaned_hr_email or len(cleaned_hr_email) > 255
    ):
        return RedirectResponse(
            "/company/profile?error=invalid_email",
            status_code=303
        )

    try:
        normalized_website = _normalize_website(website)
    except ValueError:
        return RedirectResponse(
            "/company/profile?error=invalid_website",
            status_code=303
        )

    new_logo_destination: Path | None = None
    has_new_logo = bool(logo and logo.filename and logo.filename.strip())

    if has_new_logo:
        original_name = Path(
            (logo.filename or "").replace("\\", "/")
        ).name
        extension = Path(original_name).suffix.lower()

        if extension not in ALLOWED_LOGO_EXTENSIONS:
            return RedirectResponse(
                "/company/profile?error=invalid_logo_type",
                status_code=303
            )

        content = logo.file.read(MAX_LOGO_SIZE + 1)
        if not content:
            return RedirectResponse(
                "/company/profile?error=empty_logo",
                status_code=303
            )

        if len(content) > MAX_LOGO_SIZE:
            return RedirectResponse(
                "/company/profile?error=logo_too_large",
                status_code=303
            )

        if not _is_valid_logo_bytes(extension, content):
            return RedirectResponse(
                "/company/profile?error=invalid_logo_file",
                status_code=303
            )

        logo_directory = (
            settings.UPLOAD_DIR / "company_logos" / str(company.id)
        )
        logo_directory.mkdir(parents=True, exist_ok=True)
        new_logo_destination = logo_directory / f"{uuid4().hex}{extension}"
        new_logo_destination.write_bytes(content)

    previous_logo_path = company.logo_path

    company.company_name = cleaned_name
    company.industry = industry.strip()[:150] or None
    company.description = description.strip() or None
    company.website = normalized_website
    company.location = location.strip()[:200] or None
    company.company_size = company_size.strip()[:50] or None
    company.contact_email = cleaned_contact_email or None
    company.contact_phone = contact_phone.strip()[:20] or None
    company.hr_name = hr_name.strip()[:150] or None
    company.hr_email = cleaned_hr_email or None
    company.hr_phone = hr_phone.strip()[:20] or None

    if new_logo_destination is not None:
        company.logo_path = str(new_logo_destination.resolve())
    elif remove_logo:
        company.logo_path = None

    try:
        db.commit()
    except Exception:
        db.rollback()
        if new_logo_destination is not None:
            new_logo_destination.unlink(missing_ok=True)
        raise

    if previous_logo_path and (new_logo_destination is not None or remove_logo):
        logo_dir = (
            settings.UPLOAD_DIR / "company_logos" / str(company.id)
        ).resolve()
        old_path = Path(previous_logo_path).resolve()
        if (
            old_path != (new_logo_destination.resolve() if new_logo_destination else None)
            and old_path.is_relative_to(logo_dir)
            and old_path.is_file()
        ):
            old_path.unlink(missing_ok=True)

    return RedirectResponse(
        "/company/profile?updated=1",
        status_code=303
    )


@router.get("/{company_id}/logo")
def get_company_logo(
    company_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    if not request.session.get("user_id"):
        return Response(status_code=401)

    company = db.query(CompanyProfile).filter(
        CompanyProfile.id == company_id
    ).first()

    if not company or not company.logo_path:
        return Response(status_code=404)

    upload_root = settings.UPLOAD_DIR.resolve()
    file_path = Path(company.logo_path).resolve()

    if not file_path.is_relative_to(upload_root) or not file_path.is_file():
        return Response(status_code=404)

    return FileResponse(path=file_path)


@router.get("/internships")
def company_internships(
    request: Request,
    db: Session = Depends(get_db)
):
    access = get_company_access(request, db)

    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    internships = db.query(Internship).filter(
        Internship.company_id == company.id
    ).order_by(
        Internship.created_at.desc()
    ).all()

    return templates.TemplateResponse(
        request=request,
        name="company_internships.html",
        context={
            "request": request,
            "user": user,
            "company": company,
            "internships": internships
        }
    )


@router.get("/internships/new")
def new_internship_page(
    request: Request,
    db: Session = Depends(get_db)
):
    access = get_company_access(request, db)

    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    if not company.is_approved:
        return RedirectResponse(
            "/company/internships?error=approval_required",
            status_code=303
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
            "form_action": "/company/internships/new"
        }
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
    db: Session = Depends(get_db)
):
    access = get_company_access(request, db)

    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    if not company.is_approved:
        return RedirectResponse(
            "/company/internships?error=approval_required",
            status_code=303
        )

    cleaned_title = title.strip()
    cleaned_description = description.strip()
    resolved_work_mode = (work_mode or internship_type).strip()

    try:
        parsed_deadline = _parse_optional_date(application_deadline)
        parsed_start_date = _parse_optional_date(start_date)
    except ValueError:
        return RedirectResponse(
            "/company/internships?error=invalid_values",
            status_code=303
        )

    if (
        not cleaned_title
        or not cleaned_description
        or duration_months < 1
        or openings < 1
        or stipend < 0
        or (resolved_work_mode and resolved_work_mode not in ALLOWED_WORK_MODES)
    ):
        return RedirectResponse(
            "/company/internships?error=invalid_values",
            status_code=303
        )

    skills = [
        skill.strip()
        for skill in required_skills.split(",")
        if skill.strip()
    ]

    internship = Internship(
        company_id=company.id,
        title=cleaned_title[:200],
        description=cleaned_description,
        eligibility=eligibility.strip() or None,
        requirements=requirements.strip() or None,
        required_skills=skills,
        location=location.strip()[:200] or None,
        work_mode=resolved_work_mode or None,
        internship_type=resolved_work_mode or None,
        duration_months=duration_months,
        stipend=stipend,
        openings=openings,
        application_deadline=parsed_deadline,
        start_date=parsed_start_date,
        status="open"
    )

    db.add(internship)
    db.commit()

    return RedirectResponse(
        "/company/internships?created=1",
        status_code=303
    )


@router.get("/internships/{internship_id}/edit")
def edit_internship_page(
    internship_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    access = get_company_access(request, db)

    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    internship = db.query(Internship).filter(
        Internship.id == internship_id,
        Internship.company_id == company.id
    ).first()

    if not internship:
        return RedirectResponse(
            "/company/internships?error=internship_not_found",
            status_code=303
        )

    if not company.is_approved:
        return RedirectResponse(
            "/company/internships?error=approval_required",
            status_code=303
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
            "form_action": f"/company/internships/{internship.id}/edit"
        }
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
    db: Session = Depends(get_db)
):
    access = get_company_access(request, db)

    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    if not company.is_approved:
        return RedirectResponse(
            "/company/internships?error=approval_required",
            status_code=303
        )

    internship = db.query(Internship).filter(
        Internship.id == internship_id,
        Internship.company_id == company.id
    ).first()

    if not internship:
        return RedirectResponse(
            "/company/internships?error=internship_not_found",
            status_code=303
        )

    cleaned_title = title.strip()
    cleaned_description = description.strip()
    resolved_work_mode = (work_mode or internship_type).strip()

    try:
        parsed_deadline = _parse_optional_date(application_deadline)
        parsed_start_date = _parse_optional_date(start_date)
    except ValueError:
        return RedirectResponse(
            "/company/internships?error=invalid_values",
            status_code=303
        )

    if (
        not cleaned_title
        or not cleaned_description
        or duration_months < 1
        or openings < 1
        or stipend < 0
        or (resolved_work_mode and resolved_work_mode not in ALLOWED_WORK_MODES)
    ):
        return RedirectResponse(
            "/company/internships?error=invalid_values",
            status_code=303
        )

    internship.title = cleaned_title[:200]
    internship.description = cleaned_description
    internship.eligibility = eligibility.strip() or None
    internship.requirements = requirements.strip() or None
    internship.required_skills = [
        skill.strip()
        for skill in required_skills.split(",")
        if skill.strip()
    ]
    internship.location = location.strip()[:200] or None
    internship.work_mode = resolved_work_mode or None
    internship.internship_type = resolved_work_mode or None
    internship.duration_months = duration_months
    internship.stipend = stipend
    internship.openings = openings
    internship.application_deadline = parsed_deadline
    internship.start_date = parsed_start_date

    db.commit()

    return RedirectResponse(
        "/company/internships?updated=1",
        status_code=303
    )


@router.post("/internships/{internship_id}/status")
def update_company_internship_status(
    internship_id: int,
    request: Request,
    status: str = Form(...),
    db: Session = Depends(get_db)
):
    access = get_company_access(request, db)

    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    if not company.is_approved:
        return RedirectResponse(
            "/company/internships?error=approval_required",
            status_code=303
        )

    if status not in ("open", "closed"):
        return RedirectResponse(
            "/company/internships?error=invalid_status",
            status_code=303
        )

    internship = db.query(Internship).filter(
        Internship.id == internship_id,
        Internship.company_id == company.id
    ).first()

    if not internship:
        return RedirectResponse(
            "/company/internships?error=internship_not_found",
            status_code=303
        )

    internship.status = status
    db.commit()

    return RedirectResponse(
        "/company/internships?status_updated=1",
        status_code=303
    )


@router.get("/applications")
def company_applications(
    request: Request,
    search: str = "",
    status: str = "",
    internship_id: str = "",
    sort_by: str = "",
    db: Session = Depends(get_db)
):
    access = get_company_access(request, db)

    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    internships = (
        db.query(Internship)
        .filter(Internship.company_id == company.id)
        .order_by(Internship.title.asc())
        .all()
    )

    all_applications = (
        db.query(InternshipApplication)
        .join(
            Internship,
            InternshipApplication.internship_id == Internship.id
        )
        .filter(Internship.company_id == company.id)
        .all()
    )

    application_stats = {
        "total": len(all_applications),
        "applied": 0,
        "under_review": 0,
        "shortlisted": 0,
        "selected": 0,
        "rejected": 0
    }

    for application in all_applications:
        application_status = (
            application.status or "applied"
        ).lower()

        if application_status in application_stats:
            application_stats[application_status] += 1

    valid_statuses = {
        "applied",
        "under_review",
        "shortlisted",
        "selected",
        "rejected",
        "withdrawn"
    }

    selected_status = status.strip().lower()

    if selected_status not in valid_statuses:
        selected_status = ""

    query = (
        db.query(InternshipApplication)
        .join(
            Internship,
            InternshipApplication.internship_id == Internship.id
        )
        .join(
            StudentProfile,
            InternshipApplication.student_id == StudentProfile.id
        )
        .join(
            User,
            StudentProfile.user_id == User.id
        )
        .filter(Internship.company_id == company.id)
    )

    search_text = search.strip()

    if search_text:
        search_pattern = f"%{search_text}%"

        query = query.filter(
            or_(
                User.full_name.ilike(search_pattern),
                User.email.ilike(search_pattern)
            )
        )

    if selected_status:
        query = query.filter(
            InternshipApplication.status == selected_status
        )

    selected_internship_id = None

    valid_sort_options = {
       "match_high",
       "match_low"
    }
    if sort_by not in valid_sort_options:
        sort_by = ""

    if internship_id.strip():
        try:
            selected_internship_id = int(internship_id)
        except ValueError:
            selected_internship_id = None

    if selected_internship_id is not None:
        query = query.filter(
            InternshipApplication.internship_id == selected_internship_id
        )

    applications = (
        query
        .order_by(InternshipApplication.applied_at.desc())
        .all()
    )

    for application in applications:
        resume_text = (
            application.resume.extracted_text
            if application.resume and application.resume.extracted_text
            else ""
        )

        application.resume_match = analyze_resume_skill_match(
            resume_text,
            application.internship.required_skills
        )

    if sort_by == "match_high":
        applications.sort(
            key=lambda application: (
                application.resume_match["score"] is None,
                -(application.resume_match["score"] or 0)
            )
        )

    elif sort_by == "match_low":
        applications.sort(
            key=lambda application: (
                application.resume_match["score"] is None,
                application.resume_match["score"] or 0
            )
        )

        
    mentors = (
        db.query(MentorProfile)
        .join(User, MentorProfile.user_id == User.id)
        .filter(
            MentorProfile.company_id == company.id,
            User.role == "mentor",
            User.is_active.is_(True)
        )
        .order_by(User.full_name.asc())
        .all()
    )

    application_ids = [
        application.id
        for application in applications
    ]

    assignments = {}

    if application_ids:
        existing_assignments = db.query(MentorAssignment).filter(
            MentorAssignment.application_id.in_(application_ids)
        ).all()

        assignments = {
            assignment.application_id: assignment
            for assignment in existing_assignments
        }

    for application in applications:
        application.mentor_assignment = assignments.get(
            application.id
        )
    
    return templates.TemplateResponse(
        request=request,
        name="company_applications.html",
        context={
            "request": request,
            "user": user,
            "company": company,
            "applications": applications,
            "mentors": mentors,
            "application_stats": application_stats,
            "internships": internships,
            "search": search_text,
            "selected_status": selected_status,
            "sort_by": sort_by,
            "selected_internship_id": selected_internship_id
        }
    )

@router.get("/applications/{application_id}/resume")
def download_application_resume(
    application_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    access = get_company_access(request, db)

    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    application = (
        db.query(InternshipApplication)
        .join(
            Internship,
            InternshipApplication.internship_id == Internship.id
        )
        .filter(
            InternshipApplication.id == application_id,
            Internship.company_id == company.id
        )
        .first()
    )

    if not application or not application.resume:
        return RedirectResponse(
            "/company/applications?error=resume_not_found",
            status_code=303
        )

    resume = application.resume

    if resume.student_id != application.student_id:
        return RedirectResponse(
            "/company/applications?error=resume_not_found",
            status_code=303
        )

    upload_root = settings.UPLOAD_DIR.resolve()
    file_path = Path(resume.file_path).resolve()

    if not file_path.is_relative_to(upload_root):
        return RedirectResponse(
            "/company/applications?error=resume_invalid_path",
            status_code=303
        )

    if not file_path.is_file():
        return RedirectResponse(
            "/company/applications?error=resume_file_missing",
            status_code=303
        )

    return FileResponse(
        path=file_path,
        filename=resume.file_name
    )


@router.post("/applications/{application_id}/status")
def update_application_status(
    application_id: int,
    request: Request,
    status: str = Form(...),
    db: Session = Depends(get_db)
):
    access = get_company_access(request, db)

    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    allowed_statuses = {
        "under_review",
        "shortlisted",
        "selected",
        "rejected"
    }

    if status not in allowed_statuses:
        return RedirectResponse(
            "/company/applications?error=invalid_status",
            status_code=303
        )

    application = (
        db.query(InternshipApplication)
        .join(
            Internship,
            InternshipApplication.internship_id == Internship.id
        )
        .filter(
            InternshipApplication.id == application_id,
            Internship.company_id == company.id
        )
        .first()
    )

    if not application:
        return RedirectResponse(
            "/company/applications?error=application_not_found",
            status_code=303
        )

    if not company.is_approved:
        return RedirectResponse(
            "/company/applications?error=approval_required",
            status_code=303
        )

    application.status = status
    db.commit()

    return RedirectResponse(
        "/company/applications?updated=1",
        status_code=303
    )


@router.post("/applications/{application_id}/mentor")
def assign_application_mentor(
    application_id: int,
    request: Request,
    mentor_id: int = Form(...),
    db: Session = Depends(get_db)
):
    access = get_company_access(request, db)

    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    if not company.is_approved:
        return RedirectResponse(
            "/company/applications?error=approval_required",
            status_code=303
        )

    application = (
        db.query(InternshipApplication)
        .join(
            Internship,
            InternshipApplication.internship_id == Internship.id
        )
        .filter(
            InternshipApplication.id == application_id,
            Internship.company_id == company.id
        )
        .first()
    )

    if not application:
        return RedirectResponse(
            "/company/applications?error=application_not_found",
            status_code=303
        )

    if application.status != "selected":
        return RedirectResponse(
            "/company/applications?error=mentor_requires_selection",
            status_code=303
        )

    mentor = (
        db.query(MentorProfile)
        .join(User, MentorProfile.user_id == User.id)
        .filter(
            MentorProfile.id == mentor_id,
            MentorProfile.company_id == company.id,
            User.role == "mentor",
            User.is_active.is_(True)
        )
        .first()
    )

    if not mentor:
        return RedirectResponse(
            "/company/applications?error=invalid_mentor",
            status_code=303
        )

    assignment = db.query(MentorAssignment).filter(
        MentorAssignment.application_id == application.id
    ).first()

    if assignment:
        assignment.mentor_id = mentor.id
        assignment.assigned_by = user.id
    else:
        assignment = MentorAssignment(
            application_id=application.id,
            mentor_id=mentor.id,
            assigned_by=user.id
        )
        db.add(assignment)

    db.commit()

    return RedirectResponse(
        "/company/applications?mentor_updated=1",
        status_code=303
    )
