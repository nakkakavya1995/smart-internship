import json
from pathlib import Path

from app.config import settings

try:
    import firebase_admin
    from firebase_admin import auth, credentials
    from firebase_admin import exceptions as firebase_exceptions
except ImportError:
    firebase_admin = None
    auth = None
    credentials = None
    firebase_exceptions = None


class FirebaseConfigError(RuntimeError):
    """Raised when Firebase Admin SDK or environment configuration is incomplete."""


class FirebaseTokenError(ValueError):
    """Raised when a Firebase ID token is missing, invalid, or revoked."""


def _load_service_account_data() -> dict:
    raw_json = settings.FIREBASE_SERVICE_ACCOUNT_JSON.strip()
    if raw_json:
        try:
            data = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise FirebaseConfigError(
                "FIREBASE_SERVICE_ACCOUNT_JSON is not valid JSON."
            ) from exc
        if not isinstance(data, dict):
            raise FirebaseConfigError(
                "FIREBASE_SERVICE_ACCOUNT_JSON must be a JSON object."
            )
        return data

    service_account_path = settings.FIREBASE_SERVICE_ACCOUNT_PATH.strip()
    if not service_account_path:
        raise FirebaseConfigError(
            "FIREBASE_SERVICE_ACCOUNT_PATH or FIREBASE_SERVICE_ACCOUNT_JSON is missing from .env."
        )

    service_account_file = Path(service_account_path)
    if not service_account_file.is_file():
        raise FirebaseConfigError(
            "Firebase service-account file was not found."
        )

    with service_account_file.open("r", encoding="utf-8") as file:
        return json.load(file)


def get_firebase_app():
    if firebase_admin is None or credentials is None or auth is None:
        raise FirebaseConfigError(
            "firebase-admin package is not installed on the server."
        )

    try:
        return firebase_admin.get_app()
    except ValueError:
        pass

    service_account_data = _load_service_account_data()
    service_account_project = service_account_data.get("project_id")

    if not service_account_project:
        raise FirebaseConfigError(
            "Firebase service-account JSON has no project_id."
        )

    configured_project = settings.FIREBASE_PROJECT_ID.strip()
    if configured_project and configured_project != service_account_project:
        raise FirebaseConfigError(
            "Firebase project ID does not match the service account."
        )

    credential = credentials.Certificate(service_account_data)
    return firebase_admin.initialize_app(
        credential,
        options={"projectId": service_account_project},
    )


def verify_firebase_token(id_token: str) -> dict:
    if not id_token or not id_token.strip():
        raise FirebaseTokenError("Firebase ID token is required.")

    firebase_app = get_firebase_app()

    try:
        return auth.verify_id_token(
            id_token.strip(),
            app=firebase_app,
            check_revoked=True,
        )
    except Exception as exc:
        if firebase_exceptions and isinstance(exc, firebase_exceptions.FirebaseError):
            raise FirebaseTokenError(
                "Firebase authentication failed. Please sign in again."
            ) from exc
        if isinstance(exc, ValueError):
            raise FirebaseTokenError("Invalid Firebase ID token.") from exc
        raise
