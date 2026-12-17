from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import MentorAssignment, MentorProfile, User
from app.routers.company_common import get_company_access, templates
from app.services.company_application_service import (
    ALLOWED_COMPANY_STATUSES,
    VALID_FILTER_STATUSES,
    VALID_SORT_OPTIONS,
    build_resume_review_context,
    evaluate_application_resume,
    get_company_application,
    get_company_application_stats,
    get_company_internships,
    get_company_mentors,
    list_company_applications,
    parse_optional_int,
    safe_company_redirect,
)

router = APIRouter(prefix="/company", tags=["Company Applications"])


def _render_applications_page(
    request: Request,
    db: Session,
    *,
    search: str,
    status: str,
    internship_id: str,
    sort_by: str,
    page_mode: str,
    active_nav: str,
    page_title: str,
    breadcrumb: str,
    welcome_eyebrow: str,
    welcome_subtitle: str,
    section_title: str,
    section_subtitle: str,
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    selected_status = status.strip().lower()
    if selected_status not in VALID_FILTER_STATUSES:
        selected_status = ""

    selected_sort = sort_by if sort_by in VALID_SORT_OPTIONS else ""
    selected_internship_id = parse_optional_int(internship_id)

    applications = list_company_applications(
        db,
        company.id,
        search=search,
        status=selected_status,
        internship_id=selected_internship_id,
        sort_by=selected_sort,
    )

    return templates.TemplateResponse(
        request=request,
        name="company_applications.html",
        context={
            "request": request,
            "user": user,
            "company": company,
            "applications": applications,
            "mentors": get_company_mentors(db, company.id),
            "application_stats": get_company_application_stats(db, company.id),
            "internships": get_company_internships(db, company.id),
            "search": search.strip(),
            "selected_status": selected_status,
            "sort_by": selected_sort,
            "selected_internship_id": selected_internship_id,
            "page_mode": page_mode,
            "active_nav": active_nav,
            "page_title": page_title,
            "breadcrumb": breadcrumb,
            "welcome_eyebrow": welcome_eyebrow,
            "welcome_subtitle": welcome_subtitle,
            "section_title": section_title,
            "section_subtitle": section_subtitle,
        },
    )


@router.get("/applications")
def company_applications(
    request: Request,
    search: str = "",
    status: str = "",
    internship_id: str = "",
    sort_by: str = "",
    db: Session = Depends(get_db),
):
    return _render_applications_page(
        request,
        db,
        search=search,
        status=status,
        internship_id=internship_id,
        sort_by=sort_by,
        page_mode="all",
        active_nav="applications",
        page_title="Student Applications",
        breadcrumb="Company Workspace / Applications",
        welcome_eyebrow="APPLICATION MANAGEMENT",
        welcome_subtitle="Review student applications, filter candidates, and manage your hiring pipeline.",
        section_title="Received Applications",
        section_subtitle="Students who applied to your internship opportunities.",
    )


@router.get("/shortlisted")
def shortlisted_candidates(
    request: Request,
    search: str = "",
    internship_id: str = "",
    sort_by: str = "ats_high",
    db: Session = Depends(get_db),
):
    return _render_applications_page(
        request,
        db,
        search=search,
        status="shortlisted",
        internship_id=internship_id,
        sort_by=sort_by,
        page_mode="shortlisted",
        active_nav="shortlisted",
        page_title="Shortlisted Candidates",
        breadcrumb="Company Workspace / Shortlisted Candidates",
        welcome_eyebrow="SHORTLIST REVIEW",
        welcome_subtitle="Review shortlisted students, compare ATS scores, and select candidates for internship offers.",
        section_title="Shortlisted Students",
        section_subtitle="Candidates shortlisted for further evaluation or final selection.",
    )


@router.get("/selected")
def selected_candidates(
    request: Request,
    search: str = "",
    internship_id: str = "",
    sort_by: str = "",
    db: Session = Depends(get_db),
):
    return _render_applications_page(
        request,
        db,
        search=search,
        status="selected",
        internship_id=internship_id,
        sort_by=sort_by,
        page_mode="selected",
        active_nav="selected",
        page_title="Selected Candidates",
        breadcrumb="Company Workspace / Selected Candidates",
        welcome_eyebrow="FINAL SELECTION",
        welcome_subtitle="Manage selected interns, update candidate statuses, and assign mentors.",
        section_title="Selected Students",
        section_subtitle="Candidates selected for your internship opportunities.",
    )


@router.get("/applications/{application_id}/review")
def review_application_detail(
    application_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    user, company = access

    application = get_company_application(db, company.id, application_id)
    if not application:
        return RedirectResponse(
            "/company/applications?error=application_not_found",
            status_code=303,
        )

    assignment = db.query(MentorAssignment).filter(
        MentorAssignment.application_id == application.id
    ).first()
    application.mentor_assignment = assignment

    return templates.TemplateResponse(
        request=request,
        name="company_application_review.html",
        context={
            "request": request,
            "user": user,
            "company": company,
            "application": application,
            "student": application.student,
            "candidate": application.student.user,
            "resume_review": build_resume_review_context(application),
            "mentors": get_company_mentors(db, company.id),
            "active_nav": "applications",
        },
    )


@router.post("/applications/{application_id}/review/analyze")
def analyze_candidate_resume(
    application_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    _, company = access
    review_url = f"/company/applications/{application_id}/review"

    application = get_company_application(db, company.id, application_id)
    if not application:
        return RedirectResponse(
            "/company/applications?error=application_not_found",
            status_code=303,
        )

    if not application.resume:
        return RedirectResponse(f"{review_url}?error=resume_not_found", status_code=303)

    try:
        evaluate_application_resume(db, application.resume)
    except ValueError:
        return RedirectResponse(f"{review_url}?error=resume_no_text", status_code=303)

    return RedirectResponse(f"{review_url}?analyzed=1", status_code=303)


@router.get("/applications/{application_id}/resume")
def download_application_resume(
    application_id: int,
    request: Request,
    inline: bool = False,
    db: Session = Depends(get_db),
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    _, company = access
    application = get_company_application(db, company.id, application_id)

    if not application or not application.resume:
        return RedirectResponse(
            "/company/applications?error=resume_not_found",
            status_code=303,
        )

    resume = application.resume
    if resume.student_id != application.student_id:
        return RedirectResponse(
            "/company/applications?error=resume_not_found",
            status_code=303,
        )

    upload_root = settings.UPLOAD_DIR.resolve()
    file_path = Path(resume.file_path).resolve()

    if not file_path.is_relative_to(upload_root):
        return RedirectResponse(
            "/company/applications?error=resume_invalid_path",
            status_code=303,
        )

    if not file_path.is_file():
        return RedirectResponse(
            "/company/applications?error=resume_file_missing",
            status_code=303,
        )

    if inline:
        return FileResponse(
            path=file_path,
            headers={"Content-Disposition": f'inline; filename="{resume.file_name}"'},
        )

    return FileResponse(path=file_path, filename=resume.file_name)


@router.post("/applications/{application_id}/status")
def update_application_status(
    application_id: int,
    request: Request,
    status: str = Form(...),
    redirect_to: str = Form("/company/applications"),
    db: Session = Depends(get_db),
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    _, company = access
    target_url = safe_company_redirect(redirect_to, "/company/applications")

    if status not in ALLOWED_COMPANY_STATUSES:
        return RedirectResponse(f"{target_url}?error=invalid_status", status_code=303)

    application = get_company_application(db, company.id, application_id)
    if not application:
        return RedirectResponse(
            f"{target_url}?error=application_not_found",
            status_code=303,
        )

    if not company.is_approved:
        return RedirectResponse(
            f"{target_url}?error=approval_required",
            status_code=303,
        )

    application.status = status
    db.commit()

    return RedirectResponse(f"{target_url}?updated=1", status_code=303)


@router.post("/applications/{application_id}/mentor")
def assign_application_mentor(
    application_id: int,
    request: Request,
    mentor_id: int = Form(...),
    redirect_to: str = Form("/company/applications"),
    db: Session = Depends(get_db),
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    user, company = access
    target_url = safe_company_redirect(redirect_to, "/company/applications")

    if not company.is_approved:
        return RedirectResponse(
            f"{target_url}?error=approval_required",
            status_code=303,
        )

    application = get_company_application(db, company.id, application_id)
    if not application:
        return RedirectResponse(
            f"{target_url}?error=application_not_found",
            status_code=303,
        )

    if application.status != "selected":
        return RedirectResponse(
            f"{target_url}?error=mentor_requires_selection",
            status_code=303,
        )

    mentor = (
        db.query(MentorProfile)
        .join(User, MentorProfile.user_id == User.id)
        .filter(
            MentorProfile.id == mentor_id,
            MentorProfile.company_id == company.id,
            User.role == "mentor",
            User.is_active.is_(True),
        )
        .first()
    )

    if not mentor:
        return RedirectResponse(f"{target_url}?error=invalid_mentor", status_code=303)

    assignment = db.query(MentorAssignment).filter(
        MentorAssignment.application_id == application.id
    ).first()

    if assignment:
        assignment.mentor_id = mentor.id
        assignment.assigned_by = user.id
    else:
        db.add(
            MentorAssignment(
                application_id=application.id,
                mentor_id=mentor.id,
                assigned_by=user.id,
            )
        )

    db.commit()

    return RedirectResponse(f"{target_url}?mentor_updated=1", status_code=303)
