import os
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

TEST_TMP_DIR = Path(tempfile.mkdtemp(prefix="internbridge_fb_test_"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest-only")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("UPLOAD_DIR", str(TEST_TMP_DIR / "uploads"))

from app.config import settings
from app.create_tables import ensure_schema_columns
from app.database import Base, get_db
from app.main import app
from app.models import CompanyProfile, User
from app.routers import auth as auth_router
from app.services.auth_service import hash_password
from app.services.firebase_service import FirebaseConfigError, FirebaseTokenError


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


def test_firebase_config_endpoint_reflects_settings(client, monkeypatch):
    monkeypatch.setattr(settings, "FIREBASE_API_KEY", "")
    monkeypatch.setattr(settings, "FIREBASE_AUTH_DOMAIN", "")
    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_APP_ID", "")

    unconfigured = client.get("/firebase-config")
    assert unconfigured.status_code == 503
    assert unconfigured.json()["enabled"] is False

    monkeypatch.setattr(settings, "FIREBASE_API_KEY", "demo-api-key")
    monkeypatch.setattr(settings, "FIREBASE_AUTH_DOMAIN", "demo.firebaseapp.com")
    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", "demo-project")
    monkeypatch.setattr(settings, "FIREBASE_APP_ID", "1:123:web:abc")

    configured = client.get("/firebase-config")
    assert configured.status_code == 200
    body = configured.json()
    assert body["enabled"] is True
    assert body["apiKey"] == "demo-api-key"
    assert body["projectId"] == "demo-project"


def test_firebase_auth_register_login_and_error_handling(client, db_session, monkeypatch):
    # Pages expose Firebase UI controls
    login_page = client.get("/login")
    assert login_page.status_code == 200
    assert 'id="google-signin"' in login_page.text
    assert 'id="firebase-email-signin"' in login_page.text
    assert 'id="firebase-forgot-password"' in login_page.text

    register_page = client.get("/register")
    assert register_page.status_code == 200
    assert 'id="firebase-email-signup"' in register_page.text

    # Missing token -> 400
    missing_resp = client.post("/auth/firebase", json={})
    assert missing_resp.status_code == 400

    # Unconfigured Firebase Admin -> 503
    def raise_config_error(_token):
        raise FirebaseConfigError("Firebase admin is not configured.")

    monkeypatch.setattr(auth_router, "verify_firebase_token", raise_config_error)
    cfg_err_resp = client.post("/auth/firebase", json={"id_token": "abc"})
    assert cfg_err_resp.status_code == 503

    # Invalid Firebase token -> 401
    def raise_token_error(_token):
        raise FirebaseTokenError("Invalid Firebase ID token.")

    monkeypatch.setattr(auth_router, "verify_firebase_token", raise_token_error)
    tok_err_resp = client.post("/auth/firebase", json={"id_token": "bad-token"})
    assert tok_err_resp.status_code == 401

    # Unverified Google account -> 403
    monkeypatch.setattr(
        auth_router,
        "verify_firebase_token",
        lambda _token: {
            "uid": "fb-uid-unverified",
            "email": "unverified@gmail.com",
            "email_verified": False,
            "firebase": {"sign_in_provider": "google.com"},
        },
    )
    unverified_resp = client.post(
        "/auth/google",
        json={"id_token": "t1", "role": "student"},
    )
    assert unverified_resp.status_code == 403

    # Valid Firebase Email/Password registration for a company user
    monkeypatch.setattr(
        auth_router,
        "verify_firebase_token",
        lambda _token: {
            "uid": "fb-uid-company-1",
            "email": "founder@nebula.io",
            "name": "Aarav Mehta",
            "email_verified": False,
            "firebase": {"sign_in_provider": "password"},
        },
    )
    reg_resp = client.post(
        "/auth/firebase",
        json={
            "id_token": "valid-token",
            "role": "company",
            "company_name": "Nebula Systems",
        },
    )
    assert reg_resp.status_code == 200
    assert reg_resp.json()["redirect_url"] == "/dashboard"
    assert reg_resp.json()["provider"] == "password"

    created_user = db_session.query(User).filter(User.email == "founder@nebula.io").first()
    assert created_user is not None
    assert created_user.firebase_uid == "fb-uid-company-1"
    assert created_user.auth_provider == "password"
    assert created_user.role == "company"
    company = db_session.query(CompanyProfile).filter(
        CompanyProfile.user_id == created_user.id
    ).first()
    assert company is not None
    assert company.company_name == "Nebula Systems"

    # Existing local user gets linked on subsequent Firebase Google login
    local_student = User(
        full_name="Meera Iyer",
        email="meera@college.edu",
        password_hash=hash_password("LocalPass123!"),
        role="student",
        is_active=True,
        is_verified=False,
    )
    db_session.add(local_student)
    db_session.commit()

    monkeypatch.setattr(
        auth_router,
        "verify_firebase_token",
        lambda _token: {
            "uid": "fb-uid-meera",
            "email": "meera@college.edu",
            "name": "Meera Iyer",
            "email_verified": True,
            "firebase": {"sign_in_provider": "google.com"},
        },
    )
    link_resp = client.post("/auth/google", json={"id_token": "google-token"})
    assert link_resp.status_code == 200
    assert link_resp.json()["redirect_url"] == "/dashboard"
    db_session.refresh(local_student)
    assert local_student.firebase_uid == "fb-uid-meera"
    assert local_student.is_verified is True
    assert local_student.auth_provider == "google.com"


def test_ensure_schema_columns_adds_firebase_user_columns():
    legacy_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with legacy_engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE users ("
                "id INTEGER PRIMARY KEY, "
                "full_name VARCHAR(150) NOT NULL, "
                "email VARCHAR(255) NOT NULL, "
                "password_hash VARCHAR(255) NOT NULL)"
            )
        )

    ensure_schema_columns(legacy_engine)
    user_cols = {c["name"] for c in inspect(legacy_engine).get_columns("users")}
    assert {"firebase_uid", "auth_provider"}.issubset(user_cols)
    legacy_engine.dispose()
