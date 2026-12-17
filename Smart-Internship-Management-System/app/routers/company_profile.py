from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import CompanyProfile
from app.routers.company_common import get_company_access, templates

MAX_LOGO_SIZE = min(settings.MAX_UPLOAD_SIZE, 5 * 1024 * 1024)
ALLOWED_LOGO_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}

router = APIRouter(prefix="/company", tags=["Company Profile"])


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


def _normalize_website(website: str) -> str | None:
    cleaned = website.strip()
    if not cleaned:
        return None
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    if len(cleaned) > 500 or " " in cleaned or "." not in cleaned:
        raise ValueError("Invalid website")
    return cleaned


def _save_company_logo(company: CompanyProfile, logo: UploadFile) -> Path:
    original_name = Path((logo.filename or "").replace("\\", "/")).name
    extension = Path(original_name).suffix.lower()

    if extension not in ALLOWED_LOGO_EXTENSIONS:
        raise ValueError("invalid_logo_type")

    content = logo.file.read(MAX_LOGO_SIZE + 1)
    if not content:
        raise ValueError("empty_logo")
    if len(content) > MAX_LOGO_SIZE:
        raise ValueError("logo_too_large")
    if not _is_valid_logo_bytes(extension, content):
        raise ValueError("invalid_logo_file")

    logo_directory = settings.UPLOAD_DIR / "company_logos" / str(company.id)
    logo_directory.mkdir(parents=True, exist_ok=True)
    destination = logo_directory / f"{uuid4().hex}{extension}"
    destination.write_bytes(content)
    return destination


def _cleanup_old_logo(
    company_id: int,
    previous_logo_path: str | None,
    new_logo_destination: Path | None,
) -> None:
    if not previous_logo_path:
        return
    logo_dir = (settings.UPLOAD_DIR / "company_logos" / str(company_id)).resolve()
    old_path = Path(previous_logo_path).resolve()
    new_resolved = new_logo_destination.resolve() if new_logo_destination else None
    if old_path != new_resolved and old_path.is_relative_to(logo_dir) and old_path.is_file():
        old_path.unlink(missing_ok=True)


@router.get("/profile")
def company_profile_page(
    request: Request,
    db: Session = Depends(get_db),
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
        },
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
    db: Session = Depends(get_db),
):
    access = get_company_access(request, db)
    if isinstance(access, RedirectResponse):
        return access

    _, company = access

    cleaned_name = company_name.strip()
    if not cleaned_name or len(cleaned_name) > 200:
        return RedirectResponse("/company/profile?error=invalid_company_name", status_code=303)

    cleaned_contact_email = contact_email.strip().lower()
    if cleaned_contact_email and ("@" not in cleaned_contact_email or len(cleaned_contact_email) > 255):
        return RedirectResponse("/company/profile?error=invalid_email", status_code=303)

    cleaned_hr_email = hr_email.strip().lower()
    if cleaned_hr_email and ("@" not in cleaned_hr_email or len(cleaned_hr_email) > 255):
        return RedirectResponse("/company/profile?error=invalid_email", status_code=303)

    try:
        normalized_website = _normalize_website(website)
    except ValueError:
        return RedirectResponse("/company/profile?error=invalid_website", status_code=303)

    new_logo_destination: Path | None = None
    has_new_logo = bool(logo and logo.filename and logo.filename.strip())

    if has_new_logo and logo is not None:
        try:
            new_logo_destination = _save_company_logo(company, logo)
        except ValueError as err:
            return RedirectResponse(f"/company/profile?error={err}", status_code=303)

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

    if new_logo_destination is not None or remove_logo:
        _cleanup_old_logo(company.id, previous_logo_path, new_logo_destination)

    return RedirectResponse("/company/profile?updated=1", status_code=303)


@router.get("/{company_id}/logo")
def get_company_logo(
    company_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    if not request.session.get("user_id"):
        return Response(status_code=401)

    company = db.query(CompanyProfile).filter(CompanyProfile.id == company_id).first()
    if not company or not company.logo_path:
        return Response(status_code=404)

    upload_root = settings.UPLOAD_DIR.resolve()
    file_path = Path(company.logo_path).resolve()

    if not file_path.is_relative_to(upload_root) or not file_path.is_file():
        return Response(status_code=404)

    return FileResponse(path=file_path)
