"""Settings. Rates and fees live here, not in code (quality requirement: Maintainability)."""
import os
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATABASE_URL = os.getenv("TRUEOWNER_DB", f"sqlite:///{BASE_DIR / 'trueowner.db'}")
# Documents are stored outside the web root and only served through authorised endpoints.
DOCUMENT_DIR = Path(os.getenv("TRUEOWNER_DOCS", BASE_DIR / "storage" / "documents"))
SECRET_KEY = os.getenv("TRUEOWNER_SECRET", "dev-only-change-me")
TOKEN_HOURS = int(os.getenv("TRUEOWNER_TOKEN_HOURS", "8"))

BASE_FEE = Decimal(os.getenv("PENALTY_BASE_FEE", "20"))
MONTHLY_INCREMENT = Decimal(os.getenv("PENALTY_MONTHLY_INCREMENT", "5"))
EXPIRY_WARNING_DAYS = int(os.getenv("EXPIRY_WARNING_DAYS", "30"))

REQUIRED_DOCS = ("national_id", "proof_of_residence", "affidavit", "sale_agreement")
DOC_LABELS = {
    "national_id": "Buyer's national ID",
    "proof_of_residence": "Proof of residence",
    "affidavit": "Affidavit",
    "sale_agreement": "Sale agreement",
}
ALLOWED_UPLOADS = {".pdf", ".jpg", ".jpeg", ".png"}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
