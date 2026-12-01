import uuid
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config, services as svc
from .db import Base, engine, get_db
from .models import (ADMIN, BUYER, OFFICER, OWNER, SELF_SERVICE_ROLES, AuditLog, Certificate, Debt,
                     Document, Penalty, Person, Transfer, Vehicle)
from .security import create_token, current_user, hash_password, require_roles, verify_password

Base.metadata.create_all(engine)
config.DOCUMENT_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="TrueOwner ZW", version="1.0")
api = APIRouter(prefix="/api")


@app.exception_handler(svc.RuleError)
async def rule_error(_, exc: svc.RuleError):
    return JSONResponse({"detail": str(exc)}, status_code=422)


# ---------------- schemas ----------------
class RegisterIn(BaseModel):
    national_id: str = Field(min_length=6, max_length=20)
    full_name: str = Field(min_length=2, max_length=120)
    address: str = ""
    phone: str = ""
    role: str
    password: str = Field(min_length=8, max_length=100)


class LoginIn(BaseModel):
    national_id: str
    password: str


class SearchIn(BaseModel):
    query: str = Field(min_length=3, max_length=30)


class TransferIn(BaseModel):
    vehicle: str
    seller_id: str
    buyer_id: str
    sale_date: date


class RejectIn(BaseModel):
    reason: str


# ---------------- serializers ----------------
def user_out(p: Person) -> dict:
    return {"national_id": p.national_id, "full_name": p.full_name, "role": p.role,
            "address": p.address, "phone": p.phone}


def person_ref(p: Person, full: bool) -> dict:
    return {"name": p.full_name, "national_id": p.national_id if full else svc.mask_id(p.national_id)}


def transfer_out(t: Transfer) -> dict:
    return {
        "transfer_id": t.transfer_id, "vin": t.vin, "plate": t.vehicle.plate,
        "vehicle": f"{t.vehicle.year} {t.vehicle.make} {t.vehicle.model}",
        "seller": person_ref(t.seller, True), "buyer": person_ref(t.buyer, True),
        "sale_date": t.sale_date.isoformat(), "status": t.status, "reason": t.reason,
        "created_on": t.created_on.isoformat(timespec="minutes"),
        "documents": [{"doc_id": d.doc_id, "doc_type": d.doc_type, "label": config.DOC_LABELS[d.doc_type],
                       "original_name": d.original_name, "verified": d.verified} for d in t.documents],
        "required_documents": [{"key": k, "label": config.DOC_LABELS[k]} for k in config.REQUIRED_DOCS],
        "certificate_id": t.certificate.cert_id if t.certificate else None,
    }


def load_transfer(db: Session, transfer_id: int, user: Person) -> Transfer:
    t = db.get(Transfer, transfer_id)
    allowed = user.role == ADMIN or user.national_id in (t.seller_id, t.buyer_id) if t else False
    if t is None or not allowed:  # same answer for both: do not reveal other people's applications
        raise HTTPException(404, "Application not found.")
    return t


# ---------------- auth (FR1) ----------------
@api.post("/auth/register", status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)):
    if body.role not in SELF_SERVICE_ROLES:
        raise HTTPException(422, "You can register as an owner or a buyer.")
    nid = body.national_id.strip().upper()
    if db.get(Person, nid):
        raise HTTPException(409, "That national ID is already registered. Sign in instead.")
    p = Person(national_id=nid, full_name=body.full_name.strip(), address=body.address.strip(),
               phone=body.phone.strip(), role=body.role, password_hash=hash_password(body.password))
    db.add(p)
    svc.audit(db, nid, "register", nid)
    db.commit()
    return {"token": create_token(p), "user": user_out(p)}


@api.post("/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    p = db.get(Person, body.national_id.strip().upper())
    if p is None or not verify_password(body.password, p.password_hash):
        raise HTTPException(401, "National ID or password is wrong.")
    return {"token": create_token(p), "user": user_out(p)}


@api.get("/me")
def me(user: Person = Depends(current_user)):
    return user_out(user)


# ---------------- vehicle search & ownership (FR2-FR7) ----------------
@api.post("/vehicles/search")
def search_vehicle(body: SearchIn, user: Person = Depends(current_user), db: Session = Depends(get_db)):
    v = svc.find_vehicle(db, body.query)
    svc.audit(db, user.national_id, "search", body.query.upper(), "found" if v else "not found")
    if v is None:
        db.commit()
        raise HTTPException(404, "No vehicle matches that plate or VIN.")
    ownership = svc.check_ownership(db, v, user.national_id)
    db.commit()
    full_id = user.role in (ADMIN, OFFICER) or v.owner_id == user.national_id
    lic, ins = svc.latest_licence(db, v.vin), svc.latest_insurance(db, v.vin)
    debts = db.scalars(select(Debt).where(Debt.vin == v.vin, Debt.status == "unpaid")).all()
    pens = db.scalars(select(Penalty).where(Penalty.vin == v.vin, Penalty.status == "open")).all()
    return {
        "vehicle": {"vin": v.vin, "plate": v.plate, "make": v.make, "model": v.model, "year": v.year},
        "owner": person_ref(v.owner, full_id),
        "ownership": ownership,
        "licence": lic and {"issue_date": lic.issue_date.isoformat(), "expiry_date": lic.expiry_date.isoformat()},
        "insurance": ins and {"insurer": ins.insurer, "expiry_date": ins.expiry_date.isoformat()},
        "debts": [{"debt_id": d.debt_id, "type": d.type, "amount": float(d.amount),
                   "due_date": d.due_date.isoformat()} for d in debts],
        "penalties": [{"penalty_id": p.penalty_id, "amount": float(p.amount),
                       "assessed_on": p.assessed_on.isoformat()} for p in pens
                      if full_id or p.user_id == user.national_id],
        "alerts": svc.vehicle_alerts(db, v),
        "open_transfer": svc.has_open_transfer(db, v.vin),
    }


# ---------------- transfers (FR8-FR11) ----------------
@api.post("/transfers", status_code=201)
def create_transfer(body: TransferIn, user: Person = Depends(require_roles(OWNER, BUYER)),
                    db: Session = Depends(get_db)):
    v = svc.find_vehicle(db, body.vehicle)
    if v is None:
        raise HTTPException(404, "No vehicle matches that plate or VIN.")
    seller_id, buyer_id = body.seller_id.strip().upper(), body.buyer_id.strip().upper()
    if user.national_id not in (seller_id, buyer_id):
        raise HTTPException(403, "You must be the seller or the buyer in this application.")
    if seller_id == buyer_id:
        raise HTTPException(422, "Seller and buyer must be different people.")
    if v.owner_id != seller_id:
        raise HTTPException(422, "The seller is not the registered owner of this vehicle.")
    if db.get(Person, buyer_id) is None:
        raise HTTPException(422, "The buyer has no TrueOwner account yet. Ask them to register first.")
    if body.sale_date > date.today():
        raise HTTPException(422, "The sale date cannot be in the future.")
    if svc.has_open_transfer(db, v.vin):
        raise HTTPException(409, "An application for this vehicle is already open.")
    t = Transfer(vin=v.vin, seller_id=seller_id, buyer_id=buyer_id, sale_date=body.sale_date,
                 created_by=user.national_id)
    db.add(t)
    db.flush()
    svc.audit(db, user.national_id, "create_transfer", str(t.transfer_id), v.vin)
    db.commit()
    return transfer_out(t)


@api.get("/transfers")
def list_transfers(status: str | None = None, user: Person = Depends(current_user),
                   db: Session = Depends(get_db)):
    q = select(Transfer).order_by(Transfer.transfer_id.desc())
    if user.role == ADMIN:
        if status:
            q = q.where(Transfer.status == status)
    elif user.role in SELF_SERVICE_ROLES:
        q = q.where((Transfer.seller_id == user.national_id) | (Transfer.buyer_id == user.national_id))
    else:
        raise HTTPException(403, "Your role cannot do this.")
    return [transfer_out(t) for t in db.scalars(q)]


@api.get("/transfers/{transfer_id}")
def get_transfer(transfer_id: int, user: Person = Depends(current_user), db: Session = Depends(get_db)):
    t = load_transfer(db, transfer_id, user)
    return {**transfer_out(t), "checks": svc.transfer_checks(db, t)}


@api.post("/transfers/{transfer_id}/documents", status_code=201)
async def upload_document(transfer_id: int, doc_type: str = Form(...), file: UploadFile = File(...),
                          user: Person = Depends(require_roles(OWNER, BUYER)),
                          db: Session = Depends(get_db)):
    t = load_transfer(db, transfer_id, user)
    if t.status != "draft":
        raise HTTPException(409, "Documents can only be changed while the application is a draft.")
    if doc_type not in config.REQUIRED_DOCS:
        raise HTTPException(422, "Unknown document type.")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in config.ALLOWED_UPLOADS:
        raise HTTPException(422, "Upload a PDF, JPG or PNG file.")
    data = await file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "That file is larger than 5 MB.")
    stored = f"{uuid.uuid4().hex}{ext}"
    (config.DOCUMENT_DIR / stored).write_bytes(data)
    for old in [d for d in t.documents if d.doc_type == doc_type]:
        (config.DOCUMENT_DIR / old.stored_name).unlink(missing_ok=True)
        t.documents.remove(old)
    t.documents.append(Document(doc_type=doc_type, stored_name=stored,
                                original_name=Path(file.filename).name[:200]))
    svc.audit(db, user.national_id, "upload", str(transfer_id), doc_type)
    db.commit()
    return transfer_out(t)


@api.post("/transfers/{transfer_id}/submit")
def submit(transfer_id: int, user: Person = Depends(require_roles(OWNER, BUYER)),
           db: Session = Depends(get_db)):
    t = load_transfer(db, transfer_id, user)
    svc.submit_transfer(db, t, user.national_id)
    db.commit()
    return {**transfer_out(t), "checks": svc.transfer_checks(db, t)}


@api.get("/documents/{doc_id}/file")
def download_document(doc_id: int, user: Person = Depends(current_user), db: Session = Depends(get_db)):
    d = db.get(Document, doc_id)
    if d is None:
        raise HTTPException(404, "Document not found.")
    load_transfer(db, d.transfer_id, user)
    svc.audit(db, user.national_id, "view_document", str(doc_id))
    db.commit()
    return FileResponse(config.DOCUMENT_DIR / d.stored_name, filename=d.original_name)


@api.post("/documents/{doc_id}/verify")
def verify_document(doc_id: int, user: Person = Depends(require_roles(ADMIN)), db: Session = Depends(get_db)):
    d = db.get(Document, doc_id)
    if d is None:
        raise HTTPException(404, "Document not found.")
    d.verified = True
    svc.audit(db, user.national_id, "verify_document", str(doc_id), d.doc_type)
    db.commit()
    return {"doc_id": d.doc_id, "verified": True}


@api.post("/transfers/{transfer_id}/approve")
def approve(transfer_id: int, user: Person = Depends(require_roles(ADMIN)), db: Session = Depends(get_db)):
    t = load_transfer(db, transfer_id, user)
    cert = svc.approve_transfer(db, t, user.national_id)
    return {**transfer_out(t), "certificate_id": cert.cert_id}


@api.post("/transfers/{transfer_id}/reject")
def reject(transfer_id: int, body: RejectIn, user: Person = Depends(require_roles(ADMIN)),
           db: Session = Depends(get_db)):
    t = load_transfer(db, transfer_id, user)
    svc.reject_transfer(db, t, user.national_id, body.reason)
    return transfer_out(t)


# ---------------- certificates & scanning (FR13, FR14) ----------------
@api.get("/certificates/{cert_id}")
def get_certificate(cert_id: int, user: Person = Depends(current_user), db: Session = Depends(get_db)):
    c = db.get(Certificate, cert_id)
    if c is None:
        raise HTTPException(404, "Certificate not found.")
    t = db.get(Transfer, c.transfer_id)
    if user.role == OFFICER:
        pass
    else:
        load_transfer(db, t.transfer_id, user)
    return {"cert_id": c.cert_id, "barcode": c.barcode, "issued_on": c.issued_on.isoformat(),
            "vehicle": {"vin": t.vin, "plate": t.vehicle.plate, "make": t.vehicle.make,
                        "model": t.vehicle.model, "year": t.vehicle.year},
            "new_owner": person_ref(t.buyer, True), "previous_owner": person_ref(t.seller, True),
            "sale_date": t.sale_date.isoformat(), "transfer_id": t.transfer_id}


@api.get("/certificates/{cert_id}/barcode.svg")
def certificate_barcode(cert_id: int, user: Person = Depends(current_user), db: Session = Depends(get_db)):
    c = db.get(Certificate, cert_id)
    if c is None:
        raise HTTPException(404, "Certificate not found.")
    return Response(svc.barcode_svg(c.barcode), media_type="image/svg+xml")


@api.get("/scan/{code}")
def scan(code: str, user: Person = Depends(require_roles(OFFICER, ADMIN)), db: Session = Depends(get_db)):
    code = code.strip().upper()
    genuine = svc.barcode_is_genuine(code)
    c = db.scalar(select(Certificate).where(Certificate.barcode == code)) if genuine else None
    svc.audit(db, user.national_id, "scan", code, "genuine" if c else "not recognised")
    db.commit()
    if c is None:
        return {"valid": False, "message": "This barcode is not a TrueOwner certificate."}
    t = db.get(Transfer, c.transfer_id)
    v = t.vehicle
    current = v.owner_id == t.buyer_id
    return {"valid": True, "current": current,
            "message": "Matches the owner of record" if current else
                       "Certificate is real but the vehicle has since changed hands",
            "vehicle": {"plate": v.plate, "vin": v.vin, "make": v.make, "model": v.model, "year": v.year},
            "owner_of_record": person_ref(v.owner, True), "certificate_holder": person_ref(t.buyer, True),
            "issued_on": c.issued_on.isoformat(), "alerts": svc.vehicle_alerts(db, v)}


# ---------------- admin tools (FR12, FR15, FR16) ----------------
@api.get("/reports")
def reports(user: Person = Depends(require_roles(ADMIN)), db: Session = Depends(get_db)):
    return svc.build_reports(db)


@api.get("/audit")
def audit_log(limit: int = 100, user: Person = Depends(require_roles(ADMIN)), db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.log_id.desc()).limit(min(limit, 500)))
    return [{"at": r.at.isoformat(timespec="seconds"), "actor": r.actor_id, "action": r.action,
             "target": r.target, "detail": r.detail} for r in rows]


@api.post("/admin/penalties/recalculate")
def recalc(user: Person = Depends(require_roles(ADMIN)), db: Session = Depends(get_db)):
    n = svc.recalculate_open_penalties(db)
    svc.audit(db, user.national_id, "recalculate_penalties", "all", f"{n} changed")
    db.commit()
    return {"updated": n}


@api.post("/admin/debts/{debt_id}/pay")
def pay_debt(debt_id: int, user: Person = Depends(require_roles(ADMIN)), db: Session = Depends(get_db)):
    d = db.get(Debt, debt_id)
    if d is None:
        raise HTTPException(404, "Debt not found.")
    d.status = "paid"
    svc.audit(db, user.national_id, "pay_debt", str(debt_id))
    db.commit()
    return {"debt_id": debt_id, "status": "paid"}


@api.post("/admin/penalties/{penalty_id}/pay")
def pay_penalty(penalty_id: int, user: Person = Depends(require_roles(ADMIN)), db: Session = Depends(get_db)):
    p = db.get(Penalty, penalty_id)
    if p is None:
        raise HTTPException(404, "Penalty not found.")
    p.status = "paid"
    svc.audit(db, user.national_id, "pay_penalty", str(penalty_id))
    db.commit()
    return {"penalty_id": penalty_id, "status": "paid"}


app.include_router(api)

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
