"""The 10 relations from the 3NF design (Figure 4.5), plus INSURANCE for FR6."""
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Roles
OWNER, BUYER, ADMIN, OFFICER = "owner", "buyer", "admin", "officer"
SELF_SERVICE_ROLES = (OWNER, BUYER)

# Transfer lifecycle: draft -> submitted -> approved | rejected
DRAFT, SUBMITTED, APPROVED, REJECTED = "draft", "submitted", "approved", "rejected"
OPEN_TRANSFER = (DRAFT, SUBMITTED)


class Person(Base):
    __tablename__ = "person"
    national_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(30), default="")
    role: Mapped[str] = mapped_column(String(10))
    password_hash: Mapped[str] = mapped_column(String(200))


class Vehicle(Base):
    __tablename__ = "vehicle"
    vin: Mapped[str] = mapped_column(String(17), primary_key=True)
    plate: Mapped[str] = mapped_column(String(12), unique=True, index=True)
    make: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(40))
    year: Mapped[int] = mapped_column(Integer)
    owner_id: Mapped[str] = mapped_column(ForeignKey("person.national_id"))
    owner: Mapped[Person] = relationship()


class Licence(Base):
    __tablename__ = "licence"
    licence_id: Mapped[int] = mapped_column(primary_key=True)
    vin: Mapped[str] = mapped_column(ForeignKey("vehicle.vin"), index=True)
    issue_date: Mapped[date] = mapped_column(Date)
    expiry_date: Mapped[date] = mapped_column(Date)


class Insurance(Base):  # simulated insurer feed
    __tablename__ = "insurance"
    insurance_id: Mapped[int] = mapped_column(primary_key=True)
    vin: Mapped[str] = mapped_column(ForeignKey("vehicle.vin"), index=True)
    insurer: Mapped[str] = mapped_column(String(60))
    expiry_date: Mapped[date] = mapped_column(Date)


class Debt(Base):  # fines, arrears, fees (simulated ZINARA / council data)
    __tablename__ = "debt"
    debt_id: Mapped[int] = mapped_column(primary_key=True)
    vin: Mapped[str] = mapped_column(ForeignKey("vehicle.vin"), index=True)
    type: Mapped[str] = mapped_column(String(40))
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    status: Mapped[str] = mapped_column(String(10), default="unpaid")
    due_date: Mapped[date] = mapped_column(Date)


class Transfer(Base):
    __tablename__ = "transfer"
    transfer_id: Mapped[int] = mapped_column(primary_key=True)
    vin: Mapped[str] = mapped_column(ForeignKey("vehicle.vin"), index=True)
    seller_id: Mapped[str] = mapped_column(ForeignKey("person.national_id"))
    buyer_id: Mapped[str] = mapped_column(ForeignKey("person.national_id"))
    sale_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default=DRAFT, index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(ForeignKey("person.national_id"))
    created_on: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_by: Mapped[str | None] = mapped_column(ForeignKey("person.national_id"), nullable=True)
    decided_on: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    vehicle: Mapped[Vehicle] = relationship()
    seller: Mapped[Person] = relationship(foreign_keys=[seller_id])
    buyer: Mapped[Person] = relationship(foreign_keys=[buyer_id])
    documents: Mapped[list["Document"]] = relationship(cascade="all, delete-orphan")
    certificate: Mapped["Certificate | None"] = relationship(uselist=False)


class Document(Base):
    __tablename__ = "document"
    doc_id: Mapped[int] = mapped_column(primary_key=True)
    transfer_id: Mapped[int] = mapped_column(ForeignKey("transfer.transfer_id"), index=True)
    doc_type: Mapped[str] = mapped_column(String(30))
    stored_name: Mapped[str] = mapped_column(String(80))
    original_name: Mapped[str] = mapped_column(String(200))
    verified: Mapped[bool] = mapped_column(Boolean, default=False)


class Certificate(Base):
    __tablename__ = "certificate"
    cert_id: Mapped[int] = mapped_column(primary_key=True)
    transfer_id: Mapped[int] = mapped_column(ForeignKey("transfer.transfer_id"), unique=True)
    barcode: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    issued_on: Mapped[date] = mapped_column(Date)


class Penalty(Base):
    __tablename__ = "penalty"
    penalty_id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("person.national_id"))
    vin: Mapped[str] = mapped_column(ForeignKey("vehicle.vin"), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    assessed_on: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="open")


class AuditLog(Base):
    __tablename__ = "audit_log"
    log_id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[str] = mapped_column(String(20))
    action: Mapped[str] = mapped_column(String(30), index=True)
    target: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
