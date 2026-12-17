import os
import sys
import tempfile
import types
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

TEST_TMP_DIR = Path(tempfile.mkdtemp(prefix="internbridge_pytest_"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest-only")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ["UPLOAD_DIR"] = str(TEST_TMP_DIR / "uploads")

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
