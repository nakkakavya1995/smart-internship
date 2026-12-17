import os
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

TEST_TMP_DIR = Path(tempfile.mkdtemp(prefix="internbridge_apps_test_"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest-only")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ["UPLOAD_DIR"] = str(TEST_TMP_DIR / "uploads")

from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models import (
    CompanyProfile,
    Internship,
    InternshipApplication,
    MentorProfile,
    Resume,
    StudentProfile,
    User,
)
from app.services.auth_service import hash_password

settings.UPLOAD_DIR = TEST_TMP_DIR / "uploads"
settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=engine,
    )
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()

    def override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield db
    finally:
        app.dependency_overrides.clear()
        db.close()
        engine.dispose()


@pytest.fixture()
def client(db_session):
    with TestClient(app) as test_client:
        yield test_client


def _setup_company_and_candidates(db_session):
    company_user = User(
        full_name="Talent Lead",
        email="talent@brightlabs.io",
        password_hash=hash_password("Password123!"),
        role="company",
        is_active=True,
        is_verified=True,
    )
    db_session.add(company_user)
    db_session.flush()

    company = CompanyProfile(
        user_id=company_user.id,
        company_name="BrightLabs",
        is_approved=True,
    )
    db_session.add(company)
    db_session.flush()

    mentor_user = User(
        full_name="Dev Mentor",
        email="mentor@brightlabs.io",
        password_hash=hash_password("Password123!"),
        role="mentor",
        is_active=True,
        is_verified=True,
    )
    db_session.add(mentor_user)
    db_session.flush()

    mentor = MentorProfile(
        user_id=mentor_user.id,
        company_id=company.id,
        designation="Staff Engineer",
    )
    db_session.add(mentor)

    internship = Internship(
        company_id=company.id,
        title="Full Stack Python Intern",
        description="Build web services and clean UIs.",
        required_skills=["Python", "FastAPI", "SQL"],
        work_mode="Hybrid",
        internship_type="Hybrid",
        duration_months=6,
        openings=2,
        status="open",
    )
    db_session.add(internship)
    db_session.flush()

    # Candidate 1 with PDF resume + existing AI feedback
    s1_user = User(
        full_name="Riya Kapoor",
        email="riya@university.edu",
        password_hash=hash_password("Password123!"),
        role="student",
        is_active=True,
        is_verified=True,
    )
    db_session.add(s1_user)
    db_session.flush()

    s1 = StudentProfile(
        user_id=s1_user.id,
        college="IIT Hyderabad",
        degree="B.Tech",
        specialization="Computer Science",
        graduation_year=2026,
        cgpa=8.9,
        location="Hyderabad",
        phone="9876543210",
        skills=["Python", "FastAPI", "SQL"],
        linkedin_url="https://linkedin.com/in/riya-kapoor",
        github_url="https://github.com/riya-kapoor",
        experience="Built FastAPI APIs during summer fellowship.",
        projects=["Smart Campus Portal"],
        certifications=["AWS Cloud Practitioner"],
    )
    db_session.add(s1)
    db_session.flush()

    resume_dir = settings.UPLOAD_DIR / "resumes" / str(s1.id)
    resume_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = resume_dir / "riya_resume.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n%Mock PDF content\n")

    r1 = Resume(
        student_id=s1.id,
        file_name="riya_resume.pdf",
        file_path=str(pdf_path.resolve()),
        file_type="pdf",
        file_size=pdf_path.stat().st_size,
        extracted_text=(
            "Skills: Python, FastAPI, SQL, Docker, Git\n"
            "Education: B.Tech Computer Science\n"
            "Projects: Built REST API with FastAPI and SQL improving latency by 40%.\n"
            "Experience: Backend Intern\n"
            "Summary: Dedicated computer science student passionate about scalable backend systems."
        ),
        ats_score=84,
        analysis_result={
            "ats_score": 84,
            "summary": "Strong backend fundamentals with Python and FastAPI.",
            "strengths": ["Clear project metrics", "Relevant FastAPI experience"],
            "weaknesses": ["Could highlight testing frameworks"],
            "suggestions": ["Ask about SQL indexing in interview"],
            "category_scores": {
                "technical_skills": 22,
                "projects_experience": 17,
                "education_certifications": 13,
                "structure_formatting": 13,
                "achievements_impact": 11,
                "keywords_summary": 8,
            },
        },
        is_primary=True,
    )
    db_session.add(r1)
    db_session.flush()

    app1 = InternshipApplication(
        student_id=s1.id,
        internship_id=internship.id,
        resume_id=r1.id,
        cover_letter="Excited to contribute to BrightLabs backend services.",
        status="applied",
    )
    db_session.add(app1)

    # Candidate 2 with unanalyzed resume text
    s2_user = User(
        full_name="Kabir Verma",
        email="kabir@university.edu",
        password_hash=hash_password("Password123!"),
        role="student",
        is_active=True,
        is_verified=True,
    )
    db_session.add(s2_user)
    db_session.flush()

    s2 = StudentProfile(
        user_id=s2_user.id,
        college="NIT Warangal",
        degree="B.Tech",
        skills=["Python"],
    )
    db_session.add(s2)
    db_session.flush()

    r2_dir = settings.UPLOAD_DIR / "resumes" / str(s2.id)
    r2_dir.mkdir(parents=True, exist_ok=True)
    docx_path = r2_dir / "kabir_resume.docx"
    docx_path.write_bytes(b"PK\x03\x04Mock docx")

    r2 = Resume(
        student_id=s2.id,
        file_name="kabir_resume.docx",
        file_path=str(docx_path.resolve()),
        file_type="docx",
        file_size=docx_path.stat().st_size,
        extracted_text=(
            "Summary: Aspiring software engineer.\n"
            "Technical Skills: Python, HTML, CSS\n"
            "Projects: Portfolio website and CLI task tracker.\n"
            "Education: B.Tech 2026"
        ),
        is_primary=True,
    )
    db_session.add(r2)
    db_session.flush()

    app2 = InternshipApplication(
        student_id=s2.id,
        internship_id=internship.id,
        resume_id=r2.id,
        status="applied",
    )
    db_session.add(app2)

    db_session.commit()
    return company_user, company, internship, mentor, app1, app2


def test_applications_filtering_resume_review_shortlist_and_selection(client, db_session):
    company_user, _, _, mentor, app1, app2 = _setup_company_and_candidates(db_session)

    login_resp = client.post(
        "/login",
        data={"email": company_user.email, "password": "Password123!"},
        follow_redirects=False,
    )
    assert login_resp.status_code == 303

    # Dashboard shows pipeline links
    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert "/company/shortlisted" in dash.text
    assert "/company/selected" in dash.text

    # 4. Applications: list, search filter, and sort by ATS
    all_apps = client.get("/company/applications?sort_by=ats_high")
    assert all_apps.status_code == 200
    assert "Riya Kapoor" in all_apps.text
    assert "Kabir Verma" in all_apps.text
    assert "Strong backend fundamentals with Python and FastAPI." in all_apps.text

    filtered = client.get("/company/applications?search=Riya")
    assert filtered.status_code == 200
    assert "Riya Kapoor" in filtered.text
    assert "Kabir Verma" not in filtered.text

    # 5. Resume Review: view inline, download, review detail, and run ATS evaluation
    inline_resume = client.get(f"/company/applications/{app1.id}/resume?inline=1")
    assert inline_resume.status_code == 200
    assert "inline;" in inline_resume.headers["content-disposition"]

    download_resume = client.get(f"/company/applications/{app1.id}/resume")
    assert download_resume.status_code == 200
    assert "attachment;" in download_resume.headers["content-disposition"]

    review_page = client.get(f"/company/applications/{app1.id}/review")
    assert review_page.status_code == 200
    assert "IIT Hyderabad" in review_page.text
    assert "https://linkedin.com/in/riya-kapoor" in review_page.text
    assert "Smart Campus Portal" in review_page.text
    assert "Strong backend fundamentals with Python and FastAPI." in review_page.text

    # Run ATS review on Kabir's previously unanalyzed resume (deterministic fallback)
    analyze_resp = client.post(
        f"/company/applications/{app2.id}/review/analyze",
        follow_redirects=False,
    )
    assert analyze_resp.status_code == 303
    assert f"/company/applications/{app2.id}/review?analyzed=1" in analyze_resp.headers["location"]

    review_kabir = client.get(f"/company/applications/{app2.id}/review")
    assert review_kabir.status_code == 200
    assert "Automated ATS assessment scored this resume" in review_kabir.text

    # 6. Shortlisted Candidates: shortlist Riya and view /company/shortlisted
    shortlist_resp = client.post(
        f"/company/applications/{app1.id}/status",
        data={"status": "shortlisted", "redirect_to": "/company/shortlisted"},
        follow_redirects=False,
    )
    assert shortlist_resp.status_code == 303
    assert shortlist_resp.headers["location"] == "/company/shortlisted?updated=1"

    shortlisted_page = client.get("/company/shortlisted")
    assert shortlisted_page.status_code == 200
    assert "Riya Kapoor" in shortlisted_page.text
    assert "Kabir Verma" not in shortlisted_page.text

    # 7. Selected Candidates: select Riya, reject Kabir, assign mentor, review /company/selected
    select_resp = client.post(
        f"/company/applications/{app1.id}/status",
        data={"status": "selected", "redirect_to": "/company/selected"},
        follow_redirects=False,
    )
    assert select_resp.status_code == 303
    assert select_resp.headers["location"] == "/company/selected?updated=1"

    reject_resp = client.post(
        f"/company/applications/{app2.id}/status",
        data={"status": "rejected", "redirect_to": "/company/applications"},
        follow_redirects=False,
    )
    assert reject_resp.status_code == 303

    mentor_resp = client.post(
        f"/company/applications/{app1.id}/mentor",
        data={"mentor_id": str(mentor.id), "redirect_to": "/company/selected"},
        follow_redirects=False,
    )
    assert mentor_resp.status_code == 303
    assert mentor_resp.headers["location"] == "/company/selected?mentor_updated=1"

    selected_page = client.get("/company/selected")
    assert selected_page.status_code == 200
    assert "Riya Kapoor" in selected_page.text
    assert "Dev Mentor" in selected_page.text
    assert "Kabir Verma" not in selected_page.text
