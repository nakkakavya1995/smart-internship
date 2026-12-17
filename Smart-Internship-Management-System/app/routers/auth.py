import secrets

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import (
    CompanyProfile,
    MentorProfile,
    StudentProfile,
    User,
)
from app.services.auth_service import (
    hash_password,
    verify_password,
)
from app.services.firebase_service import (
    FirebaseConfigError,
    FirebaseTokenError,
    verify_firebase_token,
)


router = APIRouter(tags=["Authentication"])

templates = Jinja2Templates(directory="app/templates")


@router.get("/register")
def register_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="register.html",
        context={
            "request": request
        }
    )


@router.post("/register")
def register_user(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    role: str = Form(...),
    company_name: str = Form(""),
    db: Session = Depends(get_db)
):
    full_name = full_name.strip()
    email = email.strip().lower()
    role = role.strip().lower()

    if not full_name or len(full_name) > 150:
        return RedirectResponse(
            url="/register?error=invalid_name",
            status_code=303
        )

    if role not in ["student", "company", "mentor"]:
        return RedirectResponse(
            url="/register?error=invalid_role",
            status_code=303
        )

    if len(password) < 8 or len(password.encode("utf-8")) > 72:
        return RedirectResponse(
            url="/register?error=invalid_password",
            status_code=303
        )

    if "@" not in email or len(email) > 255:
        return RedirectResponse(
            url="/register?error=invalid_email",
            status_code=303
        )

    existing_user = db.query(User).filter(
        User.email == email
    ).first()

    if existing_user:
        return RedirectResponse(
            url="/register?error=email_exists",
            status_code=303
        )

    try:
        user = User(
            full_name=full_name,
            email=email,
            password_hash=hash_password(password),
            role=role,
            is_active=True,
            is_verified=False
        )

        db.add(user)
        db.flush()

        if role == "student":
            profile = StudentProfile(
                user_id=user.id
            )

        elif role == "company":
            profile = CompanyProfile(
                user_id=user.id,
                company_name=company_name.strip() or full_name
            )

        else:
            profile = MentorProfile(
                user_id=user.id
            )

        db.add(profile)
        db.commit()

        return RedirectResponse(
            url="/login?registered=1",
            status_code=303
        )

    except IntegrityError:
        db.rollback()

        return RedirectResponse(
            url="/register?error=email_exists",
            status_code=303
        )

    except Exception:
        db.rollback()
        raise


@router.get("/login")
def login_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "request": request
        }
    )


@router.post("/login")
def login_user(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db)
):
    email = email.strip().lower()

    user = db.query(User).filter(
        User.email == email
    ).first()

    if not user or not verify_password(
        password,
        user.password_hash
    ):
        return RedirectResponse(
            url="/login?error=invalid",
            status_code=303
        )

    if not user.is_active:
        return RedirectResponse(
            url="/login?error=inactive",
            status_code=303
        )

    request.session.clear()
    request.session["user_id"] = user.id
    request.session["user_role"] = user.role

    dashboard_url = (
        "/admin" if user.role == "admin"
        else "/mentor/dashboard" if user.role == "mentor"
        else "/dashboard"
    )
    return RedirectResponse(
    url=dashboard_url,
    status_code=303
    )

@router.post("/logout")
def logout_user(request: Request):
    request.session.clear()

    return RedirectResponse(
        url="/login?logout=1",
        status_code=303
    )


@router.get("/firebase-config")
def firebase_config():
    if not settings.has_firebase_web_config:
        return JSONResponse(
            status_code=503,
            content={
                "enabled": False,
                "detail": "Firebase authentication is not configured yet. Add FIREBASE_* settings to .env.",
            }
        )

    return {
        "enabled": True,
        "apiKey": settings.FIREBASE_API_KEY,
        "authDomain": settings.FIREBASE_AUTH_DOMAIN,
        "projectId": settings.FIREBASE_PROJECT_ID,
        "storageBucket": settings.FIREBASE_STORAGE_BUCKET,
        "messagingSenderId": settings.FIREBASE_MESSAGING_SENDER_ID,
        "appId": settings.FIREBASE_APP_ID,
    }


def _dashboard_url_for_role(role: str) -> str:
    if role == "admin":
        return "/admin"
    if role == "mentor":
        return "/mentor/dashboard"
    return "/dashboard"


async def _authenticate_firebase_request(request: Request, db: Session):
    try:
        data = await request.json()

        id_token = (data.get("id_token") or "").strip()
        requested_role = (data.get("role") or "").strip().lower()
        company_name = (data.get("company_name") or "").strip()
        provided_name = (data.get("full_name") or "").strip()

        if not id_token:
            return JSONResponse(
                status_code=400,
                content={"detail": "Firebase authentication token is missing."}
            )

        decoded_token = verify_firebase_token(id_token)

        firebase_uid = (
            decoded_token.get("uid")
            or decoded_token.get("user_id")
            or ""
        ).strip()
        email = (decoded_token.get("email") or "").strip().lower()
        full_name = (decoded_token.get("name") or provided_name).strip()
        email_verified = bool(decoded_token.get("email_verified", False))
        sign_in_provider = (
            (decoded_token.get("firebase") or {}).get("sign_in_provider")
            or "firebase"
        )

        if not email:
            return JSONResponse(
                status_code=403,
                content={"detail": "A valid email address is required for Firebase sign-in."}
            )

        if sign_in_provider == "google.com" and not email_verified:
            return JSONResponse(
                status_code=403,
                content={"detail": "Please use a verified Google email address."}
            )

        if not full_name:
            full_name = email.split("@")[0]

        user = None
        if firebase_uid:
            user = db.query(User).filter(User.firebase_uid == firebase_uid).first()
        if not user:
            user = db.query(User).filter(User.email == email).first()

        if user:
            if not user.is_active:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Your account is inactive. Please contact support."}
                )

            if firebase_uid and not user.firebase_uid:
                user.firebase_uid = firebase_uid
            if email_verified:
                user.is_verified = True
            if user.auth_provider == "local" and sign_in_provider:
                user.auth_provider = sign_in_provider

        else:
            if requested_role not in ["student", "company", "mentor"]:
                return JSONResponse(
                    status_code=400,
                    content={
                        "detail": "Please select an account type on the registration page."
                    }
                )

            user = User(
                full_name=full_name[:150],
                email=email,
                password_hash=hash_password(secrets.token_urlsafe(32)),
                role=requested_role,
                firebase_uid=firebase_uid or None,
                auth_provider=sign_in_provider[:30],
                is_active=True,
                is_verified=email_verified,
            )

            db.add(user)
            db.flush()

            if requested_role == "student":
                profile = StudentProfile(user_id=user.id)
            elif requested_role == "company":
                profile = CompanyProfile(
                    user_id=user.id,
                    company_name=(company_name or full_name)[:200],
                )
            else:
                profile = MentorProfile(user_id=user.id)

            db.add(profile)

        db.commit()
        db.refresh(user)

        request.session.clear()
        request.session["user_id"] = user.id
        request.session["user_role"] = user.role
        request.session["auth_provider"] = sign_in_provider

        return {
            "success": True,
            "redirect_url": _dashboard_url_for_role(user.role),
            "provider": sign_in_provider,
        }

    except FirebaseConfigError as exc:
        db.rollback()
        return JSONResponse(
            status_code=503,
            content={"detail": str(exc)}
        )

    except FirebaseTokenError as exc:
        db.rollback()
        return JSONResponse(
            status_code=401,
            content={"detail": str(exc)}
        )

    except (ValueError, TypeError):
        db.rollback()
        return JSONResponse(
            status_code=400,
            content={"detail": "Invalid Firebase authentication request."}
        )

    except Exception:
        db.rollback()
        raise


@router.post("/auth/firebase")
async def firebase_auth(
    request: Request,
    db: Session = Depends(get_db)
):
    return await _authenticate_firebase_request(request, db)


@router.post("/auth/google")
async def google_auth(
    request: Request,
    db: Session = Depends(get_db)
):
    return await _authenticate_firebase_request(request, db)

