# TrueOwner ZW

Digital vehicle ownership exchange, verification, tracking and enforcement for Zimbabwe.
Implements Chapters 3 and 4 of the project report (FR1–FR16, the 10-relation 3NF schema,
the pseudocode for `CheckOwnership`, `CalculatePenalty` and `ApproveTransfer`).

**Stack:** Python 3.12 · FastAPI · SQLAlchemy 2 (SQLite, swap `TRUEOWNER_DB` for PostgreSQL) · plain HTML/CSS/JS front end.

## Run it
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m app.seed                      # demo users, vehicles, one stale sale
uvicorn app.main:app --reload           # open http://localhost:8000
pytest                                  # 26 tests
```
API docs: http://localhost:8000/docs

Demo accounts (password `Passw0rd!`): admin `63-000001A00`, officer `63-000002B00`,
owners `63-123456A42` and `63-234567B21`, buyers `63-345678C33` and `63-456789D44`.

## Try this
1. Sign in as buyer **Farai** and search `ACV 9012`: sold 7 months ago, still in the seller's name, penalty US$55 (20 + 7 × 5).
2. As owner **Tendai**, search `AEX 1234`, start a change of ownership to Nyasha (`63-456789D44`).
3. As **Nyasha**, upload the four documents and submit. `ADZ 5678` shows the blocked path (unpaid fine).
4. As **admin**, verify documents, approve: owner changes, certificate with barcode is issued.
5. As **officer**, paste the barcode into Scan certificate.

## How the design maps to code
| Design | Where |
|---|---|
| FR1 register / log in (hashed passwords, roles) | `security.py`, `/api/auth/*` |
| FR2–FR4 vehicles, search by plate or VIN, owner shown | `/api/vehicles/search` |
| FR5 owner-of-record check | `services.check_ownership` |
| FR6–FR7 licence, insurance, fines, alerts | `services.vehicle_alerts` |
| FR8–FR10 transfer form, uploads, pre-submission checks | `/api/transfers/*`, `services.transfer_checks` |
| FR11 approve / reject with reason | `services.approve_transfer`, `reject_transfer` |
| FR12 penalty grows monthly | `services.calculate_penalty`, `/api/admin/penalties/recalculate` |
| FR13 owner update + barcoded certificate | `services.approve_transfer` (one transaction) |
| FR14 barcode scan | `/api/scan/{code}` |
| FR15 audit log | `AuditLog`, written on search, approval, penalty, scan |
| FR16 reports | `/api/reports` |
| Rates and fees are settings | `config.py` / env vars `PENALTY_BASE_FEE`, `PENALTY_MONTHLY_INCREMENT` |
| Documents outside the web root | `storage/documents`, served only via authorised endpoint |

## Decisions that go beyond the report
- **Who is penalised:** only a buyer who has declared a sale (an open application) that is still not transferred. Someone merely searching is told "Not the registered owner", nothing more. The report's pseudocode penalises any non-owner; that would fine shoppers.
- **Penalty is one row per user and vehicle**, updated rather than duplicated on every search.
- **Barcode** is `TO<transfer>-<VIN>-<6-char HMAC-style tag>`, so a forged code is rejected without a database lookup. A real certificate for a vehicle that has since been resold scans as "Out of date".
- **Self-registration** is limited to owner and buyer. Admin and officer accounts are created by the administrator (seed script here).
- ZINARA and insurer data are tables seeded with demo values, as the report states.

## Before real use
Set `TRUEOWNER_SECRET`, serve over HTTPS, add login rate limiting, move to PostgreSQL, add real payment / ZINARA / insurer integrations, and have Alembic manage migrations.
