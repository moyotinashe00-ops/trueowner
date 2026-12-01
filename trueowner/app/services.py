"""Business rules from the design: ownership check, penalty, pre-submission checks, atomic approval."""
import hashlib
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

from barcode import Code128
from barcode.writer import SVGWriter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import config
from .models import (APPROVED, OPEN_TRANSFER, Certificate, Debt, Insurance, Licence, Penalty,
                     Transfer, Vehicle, AuditLog, SUBMITTED, utcnow)


class RuleError(Exception):
    """A business rule stopped the action; the message is shown to the user."""


# ---------- helpers ----------
def normalise_plate(text: str) -> str:
    return "".join(ch for ch in text.upper() if ch.isalnum())


def find_vehicle(db: Session, query: str) -> Vehicle | None:
    key = normalise_plate(query)
    if not key:
        return None
    by_plate = db.scalar(select(Vehicle).where(
        func.replace(func.replace(func.upper(Vehicle.plate), " ", ""), "-", "") == key))
    return by_plate or db.get(Vehicle, key)


def mask_id(national_id: str) -> str:
    return national_id[:2] + "•" * max(len(national_id) - 4, 0) + national_id[-2:]


def audit(db: Session, actor: str, action: str, target: str, detail: str = "") -> None:
    db.add(AuditLog(actor_id=actor, action=action, target=target, detail=detail))


# ---------- penalty (FR12) ----------
def whole_months_between(start: date, end: date) -> int:
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    return max(months, 0)


def calculate_penalty(sale_date: date, today: date | None = None) -> Decimal:
    """BASE_FEE + whole months since the sale x MONTHLY_INCREMENT (default 20 + 5/month)."""
    months = whole_months_between(sale_date, today or date.today())
    return config.BASE_FEE + months * config.MONTHLY_INCREMENT


def upsert_penalty(db: Session, user_id: str, vin: str, amount: Decimal) -> Penalty:
    pen = db.scalar(select(Penalty).where(Penalty.user_id == user_id, Penalty.vin == vin,
                                          Penalty.status == "open"))
    if pen is None:
        pen = Penalty(user_id=user_id, vin=vin, amount=amount, assessed_on=date.today())
        db.add(pen)
    else:
        pen.amount, pen.assessed_on = amount, date.today()
    return pen


def declared_sale(db: Session, vin: str, buyer_id: str) -> Transfer | None:
    """The unapproved transfer in which this user is the buyer: their claim to be the new owner."""
    return db.scalar(select(Transfer).where(
        Transfer.vin == vin, Transfer.buyer_id == buyer_id, Transfer.status != APPROVED)
        .order_by(Transfer.sale_date.asc()))


def check_ownership(db: Session, vehicle: Vehicle, user_id: str) -> dict:
    """FR5. Compare the user with the owner of record.

    A penalty is only charged to a buyer who has declared a sale that is still not transferred;
    someone who is merely looking at a car is told they are not the owner, nothing more.
    """
    if vehicle.owner_id == user_id:
        return {"verified": True, "message": "Owner verified", "penalty": None}
    sale = declared_sale(db, vehicle.vin, user_id)
    if sale is None:
        return {"verified": False, "message": "Not the registered owner", "penalty": None}
    amount = calculate_penalty(sale.sale_date)
    pen = upsert_penalty(db, user_id, vehicle.vin, amount)
    audit(db, user_id, "penalty", vehicle.vin, f"{amount} for sale on {sale.sale_date}")
    return {"verified": False, "message": "Not the registered owner",
            "penalty": {"amount": float(amount), "sale_date": sale.sale_date.isoformat(),
                        "months": whole_months_between(sale.sale_date, date.today()),
                        "penalty_id": pen.penalty_id}}


def recalculate_open_penalties(db: Session) -> int:
    changed = 0
    for pen in db.scalars(select(Penalty).where(Penalty.status == "open")):
        sale = declared_sale(db, pen.vin, pen.user_id)
        if sale is None:
            continue
        new = calculate_penalty(sale.sale_date)
        if new != pen.amount:
            pen.amount, pen.assessed_on = new, date.today()
            changed += 1
    return changed


# ---------- vehicle status (FR6, FR7) ----------
def outstanding_debts(db: Session, vin: str) -> Decimal:
    debts = db.scalar(select(func.coalesce(func.sum(Debt.amount), 0))
                      .where(Debt.vin == vin, Debt.status == "unpaid"))
    pens = db.scalar(select(func.coalesce(func.sum(Penalty.amount), 0))
                     .where(Penalty.vin == vin, Penalty.status == "open"))
    return Decimal(debts) + Decimal(pens)


def latest_licence(db: Session, vin: str) -> Licence | None:
    return db.scalar(select(Licence).where(Licence.vin == vin).order_by(Licence.expiry_date.desc()))


def latest_insurance(db: Session, vin: str) -> Insurance | None:
    return db.scalar(select(Insurance).where(Insurance.vin == vin).order_by(Insurance.expiry_date.desc()))


def _expiry_alert(name: str, expiry: date | None, today: date) -> dict:
    if expiry is None:
        return {"level": "urgent", "text": f"No {name} on record"}
    if expiry < today:
        return {"level": "urgent", "text": f"{name.capitalize()} expired on {expiry.isoformat()}"}
    left = (expiry - today).days
    if left <= config.EXPIRY_WARNING_DAYS:
        return {"level": "notice", "text": f"{name.capitalize()} expires in {left} days"}
    return {"level": "ok", "text": f"{name.capitalize()} valid until {expiry.isoformat()}"}


def vehicle_alerts(db: Session, vehicle: Vehicle) -> list[dict]:
    today = date.today()
    lic, ins = latest_licence(db, vehicle.vin), latest_insurance(db, vehicle.vin)
    alerts = [_expiry_alert("licence", lic and lic.expiry_date, today),
              _expiry_alert("insurance", ins and ins.expiry_date, today)]
    owing = outstanding_debts(db, vehicle.vin)
    alerts.append({"level": "urgent", "text": f"US${owing:.2f} unpaid in debts and penalties"}
                  if owing > 0 else {"level": "ok", "text": "No unpaid debts"})
    return alerts


# ---------- transfer checks (FR10) ----------
def transfer_checks(db: Session, t: Transfer) -> list[dict]:
    today = date.today()
    have = {d.doc_type for d in t.documents}
    missing = [config.DOC_LABELS[k] for k in config.REQUIRED_DOCS if k not in have]
    lic, ins = latest_licence(db, t.vin), latest_insurance(db, t.vin)
    owing = outstanding_debts(db, t.vin)
    return [
        {"key": "documents", "ok": not missing,
         "detail": "All four documents uploaded" if not missing else "Missing: " + ", ".join(missing)},
        {"key": "licence", "ok": bool(lic and lic.expiry_date >= today),
         "detail": "Licence is current" if lic and lic.expiry_date >= today else "Licence is expired or missing"},
        {"key": "insurance", "ok": bool(ins and ins.expiry_date >= today),
         "detail": "Insurance is current" if ins and ins.expiry_date >= today else "Insurance is expired or missing"},
        {"key": "debts", "ok": owing == 0,
         "detail": "No unpaid debts" if owing == 0 else f"US${owing:.2f} must be cleared first"},
    ]


def submit_transfer(db: Session, t: Transfer, actor: str) -> None:
    if t.status != "draft":
        raise RuleError("Only a draft application can be submitted.")
    failed = [c["detail"] for c in transfer_checks(db, t) if not c["ok"]]
    if failed:
        raise RuleError("Fix these before submitting: " + "; ".join(failed))
    t.status = SUBMITTED
    audit(db, actor, "submit", str(t.transfer_id), t.vin)


# ---------- certificate & approval (FR11, FR13) ----------
def make_barcode_text(transfer_id: int, vin: str) -> str:
    from .config import SECRET_KEY
    tag = hashlib.sha256(f"{SECRET_KEY}|{transfer_id}|{vin}".encode()).hexdigest()[:6].upper()
    return f"TO{transfer_id:06d}-{vin}-{tag}"


def barcode_is_genuine(code: str) -> bool:
    try:
        head, vin, tag = code.rsplit("-", 2) if code.count("-") >= 2 else (None, None, None)
        return head is not None and make_barcode_text(int(head[2:]), vin) == code
    except ValueError:
        return False


def barcode_svg(code: str) -> bytes:
    buf = BytesIO()
    Code128(code, writer=SVGWriter()).write(buf, options={"module_height": 12, "font_size": 5,
                                                          "text_distance": 3, "quiet_zone": 3})
    return buf.getvalue()


def approve_transfer(db: Session, t: Transfer, admin_id: str) -> Certificate:
    """One transaction: owner update + certificate + audit entry commit together or not at all."""
    if t.status != SUBMITTED:
        raise RuleError("Only a submitted application can be approved.")
    if outstanding_debts(db, t.vin) > 0:
        raise RuleError("Clear debts first.")
    failed = [c["detail"] for c in transfer_checks(db, t) if not c["ok"]]
    if failed:
        raise RuleError("; ".join(failed))
    if any(not d.verified for d in t.documents):
        raise RuleError("Verify every document before approving.")
    vehicle = db.get(Vehicle, t.vin)
    if vehicle.owner_id != t.seller_id:
        raise RuleError("The seller is no longer the owner of record.")
    try:
        vehicle.owner_id = t.buyer_id
        t.status, t.decided_by, t.decided_on = APPROVED, admin_id, utcnow()
        cert = Certificate(transfer_id=t.transfer_id, issued_on=date.today(),
                           barcode=make_barcode_text(t.transfer_id, t.vin))
        db.add(cert)
        # The new owner's penalty is settled by the transfer; payment stays on the penalty record.
        audit(db, admin_id, "approve", str(t.transfer_id), f"{t.vin}: {t.seller_id} -> {t.buyer_id}")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return cert


def reject_transfer(db: Session, t: Transfer, admin_id: str, reason: str) -> None:
    if t.status != SUBMITTED:
        raise RuleError("Only a submitted application can be rejected.")
    if not reason.strip():
        raise RuleError("Give a reason for the rejection.")
    t.status, t.reason, t.decided_by, t.decided_on = "rejected", reason.strip(), admin_id, utcnow()
    audit(db, admin_id, "reject", str(t.transfer_id), reason.strip())
    db.commit()


def has_open_transfer(db: Session, vin: str) -> bool:
    return db.scalar(select(func.count()).select_from(Transfer)
                     .where(Transfer.vin == vin, Transfer.status.in_(OPEN_TRANSFER))) > 0


# ---------- reports (FR16) ----------
def build_reports(db: Session) -> dict:
    by_status = dict(db.execute(select(Transfer.status, func.count()).group_by(Transfer.status)).all())
    by_month = [{"month": m, "count": c} for m, c in db.execute(
        select(func.strftime("%Y-%m", Transfer.created_on).label("m"), func.count())
        .group_by("m").order_by("m")).all()] if db.bind.dialect.name == "sqlite" else []
    pen_n, pen_sum = db.execute(select(func.count(), func.coalesce(func.sum(Penalty.amount), 0))
                                .where(Penalty.status == "open")).one()
    debts = [{"type": t, "count": c, "total": float(s)} for t, c, s in db.execute(
        select(Debt.type, func.count(), func.sum(Debt.amount)).where(Debt.status == "unpaid")
        .group_by(Debt.type)).all()]
    return {"transfers_by_status": by_status, "transfers_by_month": by_month,
            "open_penalties": {"count": pen_n, "total": float(pen_sum)}, "unpaid_debts": debts}
