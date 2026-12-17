from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    Internship,
    InternshipApplication,
    MentorAssignment,
    MentorProfile,
    Resume,
    StudentProfile,
    User,
)
from app.services.ai_resume_service import (
    analyze_resume,
    calculate_category_scores,
    detect_missing_keywords,
    detect_skills,
)
from app.services.skill_match_service import analyze_resume_skill_match

ALLOWED_COMPANY_STATUSES = {
    "under_review",
    "shortlisted",
    "selected",
    "rejected",
}

VALID_FILTER_STATUSES = {
    "applied",
    "under_review",
    "shortlisted",
    "selected",
    "rejected",
    "withdrawn",
}

VALID_SORT_OPTIONS = {
    "match_high",
    "match_low",
    "ats_high",
    "ats_low",
}


def safe_company_redirect(target: str | None, fallback: str) -> str:
    """Allow only internal /company/ redirects."""
    if target and target.startswith("/company/"):
        return target.split("?")[0]
    return fallback


def parse_optional_int(raw_value: str | None) -> int | None:
    if not raw_value or not raw_value.strip():
        return None
    try:
        return int(raw_value.strip())
    except ValueError:
        return None


def get_company_application_stats(db: Session, company_id: int) -> dict:
    applications = (
        db.query(InternshipApplication.status)
        .join(Internship, InternshipApplication.internship_id == Internship.id)
        .filter(Internship.company_id == company_id)
        .all()
    )

    stats = {
        "total": len(applications),
        "applied": 0,
        "under_review": 0,
        "shortlisted": 0,
        "selected": 0,
        "rejected": 0,
    }
    for (raw_status,) in applications:
        normalized = (raw_status or "applied").lower()
        if normalized in stats:
            stats[normalized] += 1
    return stats


def get_company_internships(db: Session, company_id: int) -> list[Internship]:
    return (
        db.query(Internship)
        .filter(Internship.company_id == company_id)
        .order_by(Internship.title.asc())
        .all()
    )


def get_company_mentors(db: Session, company_id: int) -> list[MentorProfile]:
    return (
        db.query(MentorProfile)
        .join(User, MentorProfile.user_id == User.id)
        .filter(
            MentorProfile.company_id == company_id,
            User.role == "mentor",
            User.is_active.is_(True),
        )
        .order_by(User.full_name.asc())
        .all()
    )


def get_company_application(
    db: Session,
    company_id: int,
    application_id: int,
) -> InternshipApplication | None:
    return (
        db.query(InternshipApplication)
        .join(Internship, InternshipApplication.internship_id == Internship.id)
        .filter(
            InternshipApplication.id == application_id,
            Internship.company_id == company_id,
        )
        .first()
    )


def _ats_score_value(application: InternshipApplication) -> float | None:
    if application.resume and application.resume.ats_score is not None:
        return float(application.resume.ats_score)
    if (
        application.resume
        and isinstance(application.resume.analysis_result, dict)
        and application.resume.analysis_result.get("ats_score") is not None
    ):
        return float(application.resume.analysis_result["ats_score"])
    return None


def _sort_applications(
    applications: list[InternshipApplication],
    sort_by: str,
) -> None:
    if sort_by == "match_high":
        applications.sort(
            key=lambda app: (
                app.resume_match["score"] is None,
                -(app.resume_match["score"] or 0),
            )
        )
    elif sort_by == "match_low":
        applications.sort(
            key=lambda app: (
                app.resume_match["score"] is None,
                app.resume_match["score"] or 0,
            )
        )
    elif sort_by == "ats_high":
        applications.sort(
            key=lambda app: (
                _ats_score_value(app) is None,
                -(_ats_score_value(app) or 0),
            )
        )
    elif sort_by == "ats_low":
        applications.sort(
            key=lambda app: (
                _ats_score_value(app) is None,
                _ats_score_value(app) or 0,
            )
        )


def list_company_applications(
    db: Session,
    company_id: int,
    *,
    search: str = "",
    status: str = "",
    internship_id: int | None = None,
    sort_by: str = "",
) -> list[InternshipApplication]:
    query = (
        db.query(InternshipApplication)
        .join(Internship, InternshipApplication.internship_id == Internship.id)
        .join(StudentProfile, InternshipApplication.student_id == StudentProfile.id)
        .join(User, StudentProfile.user_id == User.id)
        .filter(Internship.company_id == company_id)
    )

    search_text = search.strip()
    if search_text:
        pattern = f"%{search_text}%"
        query = query.filter(
            or_(
                User.full_name.ilike(pattern),
                User.email.ilike(pattern),
            )
        )

    if status in VALID_FILTER_STATUSES:
        query = query.filter(InternshipApplication.status == status)

    if internship_id is not None:
        query = query.filter(InternshipApplication.internship_id == internship_id)

    applications = query.order_by(InternshipApplication.applied_at.desc()).all()

    for application in applications:
        resume_text = (
            application.resume.extracted_text
            if application.resume and application.resume.extracted_text
            else ""
        )
        application.resume_match = analyze_resume_skill_match(
            resume_text,
            application.internship.required_skills,
        )

    if sort_by in VALID_SORT_OPTIONS:
        _sort_applications(applications, sort_by)

    application_ids = [app.id for app in applications]
    assignments = {}
    if application_ids:
        rows = db.query(MentorAssignment).filter(
            MentorAssignment.application_id.in_(application_ids)
        ).all()
        assignments = {row.application_id: row for row in rows}

    for application in applications:
        application.mentor_assignment = assignments.get(application.id)

    return applications


def build_resume_review_context(application: InternshipApplication) -> dict:
    """Assemble skill match, ATS score, and structured AI feedback for review."""
    resume = application.resume
    resume_text = resume.extracted_text if resume and resume.extracted_text else ""
    skill_match = analyze_resume_skill_match(
        resume_text,
        application.internship.required_skills,
    )

    analysis = (
        resume.analysis_result
        if resume and isinstance(resume.analysis_result, dict)
        else {}
    )
    ats_score = _ats_score_value(application)

    return {
        "has_resume": resume is not None,
        "has_readable_text": bool(resume_text.strip()),
        "ats_score": ats_score,
        "analysis": analysis,
        "category_scores": analysis.get("category_scores", {}),
        "summary": analysis.get("summary", ""),
        "strengths": analysis.get("strengths", []),
        "weaknesses": analysis.get("weaknesses", []),
        "suggestions": analysis.get("suggestions", []),
        "formatting_feedback": analysis.get("formatting_feedback", []),
        "detected_skills": analysis.get("detected_skills", []),
        "missing_keywords": analysis.get("missing_keywords", []),
        "skill_match": skill_match,
    }


def evaluate_application_resume(db: Session, resume: Resume) -> dict:
    """Run AI ATS review when Groq is configured, or rule-based ATS scoring otherwise."""
    text = (resume.extracted_text or "").strip()
    if len(text) < 20:
        raise ValueError("no_readable_text")

    if settings.GROQ_API_KEY and len(text) >= 100:
        try:
            analysis = analyze_resume(text)
            resume.ats_score = analysis["ats_score"]
            resume.analysis_result = analysis
            db.commit()
            return analysis
        except Exception:
            # Fall back to deterministic local ATS scoring if AI API is unreachable.
            pass

    category_scores = calculate_category_scores(text)
    ats_score = round(sum(category_scores.values()), 2)
    detected = detect_skills(text)
    missing = detect_missing_keywords(text)

    strengths = []
    if category_scores.get("technical_skills", 0) >= 15:
        strengths.append("Strong technical skill coverage detected in the resume.")
    if category_scores.get("projects_experience", 0) >= 12:
        strengths.append("Relevant project and hands-on experience documented.")
    if category_scores.get("structure_formatting", 0) >= 10:
        strengths.append("Well-structured sections for quick recruiter review.")

    suggestions = []
    if missing:
        suggestions.append(
            f"Candidate could strengthen profile with keywords: {', '.join(missing[:5])}."
        )
    if category_scores.get("achievements_impact", 0) < 8:
        suggestions.append("Look for measurable outcomes during the interview.")

    analysis = {
        "ats_score": ats_score,
        "category_scores": category_scores,
        "summary": (
            f"Automated ATS assessment scored this resume at {ats_score}/100 "
            f"with {len(detected)} detected skills."
        ),
        "strengths": strengths,
        "weaknesses": [],
        "suggestions": suggestions,
        "formatting_feedback": [],
        "detected_skills": detected,
        "missing_keywords": missing,
    }
    resume.ats_score = ats_score
    resume.analysis_result = analysis
    db.commit()
    return analysis
