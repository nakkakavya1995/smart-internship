import os
import sys
import tempfile
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _ensure_optional_module_stubs():
    """Provide minimal stubs for heavy optional runtime deps during unit tests."""
    if "firebase_admin" not in sys.modules:
        try:
            import firebase_admin  # noqa: F401
        except ImportError:
            fb_mod = types.ModuleType("firebase_admin")
            fb_auth = types.ModuleType("firebase_admin.auth")
            fb_creds = types.ModuleType("firebase_admin.credentials")
            fb_exc = types.ModuleType("firebase_admin.exceptions")
            fb_exc.FirebaseError = Exception
            fb_mod.auth = fb_auth
            fb_mod.credentials = fb_creds
            fb_mod.exceptions = fb_exc
            sys.modules["firebase_admin"] = fb_mod
            sys.modules["firebase_admin.auth"] = fb_auth
            sys.modules["firebase_admin.credentials"] = fb_creds
            sys.modules["firebase_admin.exceptions"] = fb_exc

    for mod_name, attrs in (
        ("fitz", {}),
        ("docx", {"Document": object}),
        ("groq", {"Groq": object}),
    ):
        if mod_name not in sys.modules:
            try:
                __import__(mod_name)
            except ImportError:
                stub = types.ModuleType(mod_name)
                for k, v in attrs.items():
                    setattr(stub, k, v)
                sys.modules[mod_name] = stub


_ensure_optional_module_stubs()

# Configure test env vars before importing app modules
TEST_TMP_DIR = Path(tempfile.mkdtemp(prefix="internbridge_test_"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest-only")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ["UPLOAD_DIR"] = str(TEST_TMP_DIR / "uploads")

from app.config import settings
from app.create_tables import ensure_schema_columns
from app.database import Base, get_db
from app.main import app
from app.models import CompanyProfile, Internship, User
from app.services.auth_service import hash_password

settings.UPLOAD_DIR = TEST_TMP_DIR / "uploads"
settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc"
    b"\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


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


def _create_user_and_login(client, db_session, *, email, role, full_name, approved=True):
    user = User(
        full_name=full_name,
        email=email,
        password_hash=hash_password("Password123!"),
        role=role,
        is_active=True,
        is_verified=True,
    )
    db_session.add(user)
    db_session.flush()

    if role == "company":
        profile = CompanyProfile(
            user_id=user.id,
            company_name=full_name,
            is_approved=approved,
        )
        db_session.add(profile)
    elif role == "student":
        from app.models import StudentProfile

        profile = StudentProfile(user_id=user.id)
        db_session.add(profile)

    db_session.commit()
    db_session.refresh(user)

    resp = client.post(
        "/login",
        data={"email": email, "password": "Password123!"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    return user


def test_ensure_schema_columns_upgrades_legacy_tables():
    legacy_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with legacy_engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE company_profiles ("
                "id INTEGER PRIMARY KEY, "
                "user_id INTEGER NOT NULL, "
                "company_name VARCHAR(200) NOT NULL)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE internships ("
                "id INTEGER PRIMARY KEY, "
                "company_id INTEGER NOT NULL, "
                "title VARCHAR(200) NOT NULL)"
            )
        )

    ensure_schema_columns(legacy_engine)
    inspector = inspect(legacy_engine)
    company_cols = {c["name"] for c in inspector.get_columns("company_profiles")}
    internship_cols = {c["name"] for c in inspector.get_columns("internships")}

    assert {
        "logo_path",
        "contact_email",
        "hr_name",
        "hr_email",
        "hr_phone",
        "updated_at",
    }.issubset(company_cols)
    assert {"eligibility", "work_mode"}.issubset(internship_cols)
    legacy_engine.dispose()


def test_company_profile_crud_and_logo_upload(client, db_session):
    user = _create_user_and_login(
        client,
        db_session,
        email="hr@acmecorp.com",
        role="company",
        full_name="Acme Corp",
        approved=False,
    )
    company = user.company_profile

    # Dashboard shows link to company profile and pending notice
    dash_resp = client.get("/dashboard")
    assert dash_resp.status_code == 200
    assert "/company/profile" in dash_resp.text
    assert "Add / Update Profile" in dash_resp.text

    # GET profile page
    profile_page = client.get("/company/profile")
    assert profile_page.status_code == 200
    assert "HR Contact Name" in profile_page.text or "HR contact name" in profile_page.text

    # POST update profile + upload PNG logo
    update_resp = client.post(
        "/company/profile",
        data={
            "company_name": "Acme Innovations",
            "industry": "Artificial Intelligence",
            "description": "Building smart enterprise software.",
            "website": "acmeinnovations.com",
            "location": "Hyderabad, India",
            "company_size": "51-200 employees",
            "contact_email": "contact@acmeinnovations.com",
            "contact_phone": "+91 90000 11111",
            "hr_name": "Priya Nair",
            "hr_email": "priya.hr@acmeinnovations.com",
            "hr_phone": "+91 90000 22222",
        },
        files={"logo": ("acme-logo.png", VALID_PNG_BYTES, "image/png")},
        follow_redirects=False,
    )
    assert update_resp.status_code == 303
    assert update_resp.headers["location"] == "/company/profile?updated=1"

    db_session.refresh(company)
    assert company.company_name == "Acme Innovations"
    assert company.industry == "Artificial Intelligence"
    assert company.description == "Building smart enterprise software."
    assert company.website == "https://acmeinnovations.com"
    assert company.location == "Hyderabad, India"
    assert company.company_size == "51-200 employees"
    assert company.contact_email == "contact@acmeinnovations.com"
    assert company.contact_phone == "+91 90000 11111"
    assert company.hr_name == "Priya Nair"
    assert company.hr_email == "priya.hr@acmeinnovations.com"
    assert company.hr_phone == "+91 90000 22222"
    assert company.logo_path is not None
    first_logo_path = Path(company.logo_path)
    assert first_logo_path.is_file()

    # Fetch uploaded logo
    logo_resp = client.get(f"/company/{company.id}/logo")
    assert logo_resp.status_code == 200
    assert logo_resp.content == VALID_PNG_BYTES

    # Dashboard now displays updated HR, contact, and logo details
    dash_after = client.get("/dashboard")
    assert dash_after.status_code == 200
    assert "Acme Innovations" in dash_after.text
    assert "Priya Nair" in dash_after.text
    assert "priya.hr@acmeinnovations.com" in dash_after.text
    assert "contact@acmeinnovations.com" in dash_after.text
    assert f"/company/{company.id}/logo" in dash_after.text

    # Reject invalid logo file type
    bad_ext_resp = client.post(
        "/company/profile",
        data={"company_name": "Acme Innovations"},
        files={"logo": ("malware.txt", b"not an image", "text/plain")},
        follow_redirects=False,
    )
    assert bad_ext_resp.status_code == 303
    assert "error=invalid_logo_type" in bad_ext_resp.headers["location"]

    # Reject forged PNG magic bytes
    bad_magic_resp = client.post(
        "/company/profile",
        data={"company_name": "Acme Innovations"},
        files={"logo": ("fake.png", b"not-a-png", "image/png")},
        follow_redirects=False,
    )
    assert bad_magic_resp.status_code == 303
    assert "error=invalid_logo_file" in bad_magic_resp.headers["location"]

    # Remove logo
    remove_resp = client.post(
        "/company/profile",
        data={
            "company_name": "Acme Innovations",
            "remove_logo": "true",
        },
        follow_redirects=False,
    )
    assert remove_resp.status_code == 303
    db_session.refresh(company)
    assert company.logo_path is None
    assert not first_logo_path.exists()
    assert client.get(f"/company/{company.id}/logo").status_code == 404


def test_post_and_edit_internship_with_all_fields(client, db_session):
    user = _create_user_and_login(
        client,
        db_session,
        email="talent@techverse.io",
        role="company",
        full_name="TechVerse Labs",
        approved=True,
    )
    company = user.company_profile

    # Upload logo too so student details view exercises logo rendering
    client.post(
        "/company/profile",
        data={
            "company_name": "TechVerse Labs",
            "industry": "Cloud Computing",
            "description": "Cloud-native tooling.",
            "website": "https://techverse.io",
            "location": "Bengaluru",
            "contact_email": "hello@techverse.io",
            "contact_phone": "9876543210",
            "hr_name": "Rohan Mehta",
            "hr_email": "rohan@techverse.io",
            "hr_phone": "9876543211",
        },
        files={"logo": ("tv.png", VALID_PNG_BYTES, "image/png")},
    )

    new_page = client.get("/company/internships/new")
    assert new_page.status_code == 200
    assert 'name="eligibility"' in new_page.text
    assert 'name="work_mode"' in new_page.text

    post_resp = client.post(
        "/company/internships/new",
        data={
            "title": "Backend Python Intern",
            "description": "Build FastAPI microservices and automated tests.",
            "required_skills": "Python, FastAPI, SQL, Docker",
            "eligibility": "B.Tech / MCA final year students with 7.0+ CGPA",
            "requirements": "Strong problem solving skills",
            "location": "Bengaluru",
            "work_mode": "Hybrid",
            "duration_months": "6",
            "stipend": "25000",
            "openings": "4",
            "application_deadline": "2027-03-31",
            "start_date": "",
        },
        follow_redirects=False,
    )
    assert post_resp.status_code == 303
    assert post_resp.headers["location"] == "/company/internships?created=1"

    internship = db_session.query(Internship).filter(
        Internship.company_id == company.id
    ).first()
    assert internship is not None
    assert internship.title == "Backend Python Intern"
    assert internship.required_skills == ["Python", "FastAPI", "SQL", "Docker"]
    assert internship.eligibility == "B.Tech / MCA final year students with 7.0+ CGPA"
    assert internship.openings == 4
    assert internship.duration_months == 6
    assert float(internship.stipend) == 25000.0
    assert internship.work_mode == "Hybrid"
    assert internship.internship_type == "Hybrid"
    assert internship.application_deadline.isoformat() == "2027-03-31"

    # Company dashboard & My Internships show the posting
    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert "Backend Python Intern" in dash.text
    assert "Hybrid" in dash.text

    my_internships = client.get("/company/internships")
    assert my_internships.status_code == 200
    assert "Backend Python Intern" in my_internships.text
    assert "B.Tech / MCA final year students" in my_internships.text

    # Edit internship
    edit_resp = client.post(
        f"/company/internships/{internship.id}/edit",
        data={
            "title": "Senior Backend Python Intern",
            "description": "Build scalable FastAPI services.",
            "required_skills": "Python, FastAPI, PostgreSQL",
            "eligibility": "Open to 2026 & 2027 CSE/IT graduates",
            "location": "Remote",
            "work_mode": "Remote",
            "duration_months": "3",
            "stipend": "30000",
            "openings": "2",
            "application_deadline": "2027-04-15",
            "start_date": "",
        },
        follow_redirects=False,
    )
    assert edit_resp.status_code == 303
    assert edit_resp.headers["location"] == "/company/internships?updated=1"

    db_session.refresh(internship)
    assert internship.title == "Senior Backend Python Intern"
    assert internship.work_mode == "Remote"
    assert internship.internship_type == "Remote"
    assert internship.openings == 2
    assert internship.duration_months == 3
    assert internship.eligibility == "Open to 2026 & 2027 CSE/IT graduates"

    # Student view renders company profile + eligibility + work mode
    _create_user_and_login(
        client,
        db_session,
        email="student1@college.edu",
        role="student",
        full_name="Asha Rao",
    )
    student_list = client.get("/student/internships")
    assert student_list.status_code == 200
    assert "Senior Backend Python Intern" in student_list.text
    assert "Remote" in student_list.text

    student_detail = client.get(f"/student/internships/{internship.id}")
    assert student_detail.status_code == 200
    assert "Open to 2026 &amp; 2027 CSE/IT graduates" in student_detail.text
    assert "TechVerse Labs" in student_detail.text
    assert "https://techverse.io" in student_detail.text
    assert f"/company/{company.id}/logo" in student_detail.text

    # Admin companies & internships views render cleanly with logo, HR details, and work mode
    _create_user_and_login(
        client,
        db_session,
        email="admin@internbridge.io",
        role="admin",
        full_name="Platform Admin",
    )
    admin_companies = client.get("/admin/companies")
    assert admin_companies.status_code == 200
    assert "TechVerse Labs" in admin_companies.text
    assert "Rohan Mehta" in admin_companies.text
    assert f"/company/{company.id}/logo" in admin_companies.text

    admin_internships = client.get("/admin/internships")
    assert admin_internships.status_code == 200
    assert "Senior Backend Python Intern" in admin_internships.text
    assert "Remote" in admin_internships.text


def test_unapproved_company_cannot_post_and_unauthenticated_logo_blocked(client, db_session):
    user = _create_user_and_login(
        client,
        db_session,
        email="pending@startup.io",
        role="company",
        full_name="Pending Startup",
        approved=False,
    )
    company = user.company_profile

    # Upload logo while unapproved (allowed for profile setup)
    client.post(
        "/company/profile",
        data={"company_name": "Pending Startup"},
        files={"logo": ("logo.png", VALID_PNG_BYTES, "image/png")},
    )

    # Unapproved company cannot open or submit internship creation
    get_new = client.get("/company/internships/new", follow_redirects=False)
    assert get_new.status_code == 303
    assert "error=approval_required" in get_new.headers["location"]

    post_new = client.post(
        "/company/internships/new",
        data={
            "title": "Blocked Intern",
            "description": "Should not be created",
            "work_mode": "Remote",
            "duration_months": "3",
            "openings": "1",
        },
        follow_redirects=False,
    )
    assert post_new.status_code == 303
    assert "error=approval_required" in post_new.headers["location"]

    # After logout, logo endpoint rejects unauthenticated requests
    client.post("/logout")
    unauth_logo = client.get(f"/company/{company.id}/logo")
    assert unauth_logo.status_code == 401
