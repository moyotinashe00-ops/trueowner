from datetime import date, timedelta

import pytest

from app import services as svc

ADMIN, OFFICER = "63-000001A00", "63-000002B00"
TENDAI, RUDO, FARAI, NYASHA = "63-123456A42", "63-234567B21", "63-345678C33", "63-456789D44"
HILUX = "AEX 1234"


# ---------- pure rules ----------
def test_penalty_is_base_plus_monthly_increment():
    assert svc.calculate_penalty(date(2026, 5, 15), date(2026, 11, 28)) == 50   # 20 + 6*5
    assert svc.calculate_penalty(date(2026, 11, 1), date(2026, 11, 28)) == 20   # no whole month yet


def test_whole_months_respects_day_of_month():
    assert svc.whole_months_between(date(2026, 1, 31), date(2026, 2, 28)) == 0
    assert svc.whole_months_between(date(2026, 1, 15), date(2026, 3, 15)) == 2


def test_barcode_tamper_detection():
    code = svc.make_barcode_text(12, "JTFHX02P800123456")
    assert svc.barcode_is_genuine(code)
    assert not svc.barcode_is_genuine(code[:-1] + ("A" if code[-1] != "A" else "B"))
    assert not svc.barcode_is_genuine("garbage")


# ---------- auth & roles ----------
def test_register_and_login(client):
    r = client.post("/api/auth/register", json={"national_id": "63-999999Z99", "full_name": "New Person",
                                                 "role": "buyer", "password": "longenough1"})
    assert r.status_code == 201
    assert client.post("/api/auth/login", json={"national_id": "63-999999Z99", "password": "bad"}).status_code == 401


def test_cannot_self_register_as_admin(client):
    r = client.post("/api/auth/register", json={"national_id": "63-888888Y88", "full_name": "Sneaky",
                                                 "role": "admin", "password": "longenough1"})
    assert r.status_code == 422


def test_endpoints_need_a_token(client):
    assert client.post("/api/vehicles/search", json={"query": HILUX}).status_code == 401


# ---------- search, privacy, alerts ----------
def test_search_by_plate_any_format_and_by_vin(client, login):
    h = login(TENDAI)
    for q in ("aex1234", "AEX-1234", "aex 1234", "JTFHX02P800123456"):
        r = client.post("/api/vehicles/search", json={"query": q}, headers=h)
        assert r.status_code == 200 and r.json()["vehicle"]["plate"] == HILUX
    assert r.json()["ownership"]["verified"] is True


def test_owner_id_is_masked_for_a_buyer_but_not_an_officer(client, login):
    buyer = client.post("/api/vehicles/search", json={"query": HILUX}, headers=login(NYASHA)).json()
    officer = client.post("/api/vehicles/search", json={"query": HILUX}, headers=login(OFFICER)).json()
    assert "•" in buyer["owner"]["national_id"] and officer["owner"]["national_id"] == TENDAI


def test_alerts_for_expiring_licence_and_unpaid_debt(client, login):
    r = client.post("/api/vehicles/search", json={"query": "ADZ 5678"}, headers=login(RUDO)).json()
    text = " | ".join(a["text"] for a in r["alerts"])
    assert "expires in" in text and "unpaid" in text


def test_search_is_audited(client, login):
    client.post("/api/vehicles/search", json={"query": HILUX}, headers=login(TENDAI))
    log = client.get("/api/audit", headers=login(ADMIN)).json()
    assert any(e["action"] == "search" and e["actor"] == TENDAI for e in log)


# ---------- ownership check & penalty (FR5, FR12) ----------
def test_buyer_with_stale_sale_is_flagged_and_penalised(client, login):
    r = client.post("/api/vehicles/search", json={"query": "ACV 9012"}, headers=login(FARAI)).json()
    assert r["ownership"]["verified"] is False
    assert r["ownership"]["penalty"]["months"] == 7
    assert r["ownership"]["penalty"]["amount"] == 55          # 20 + 7*5
    assert any("unpaid" in a["text"] for a in r["alerts"])


def test_searching_twice_does_not_stack_penalties(client, login):
    for _ in range(3):
        r = client.post("/api/vehicles/search", json={"query": "ACV 9012"}, headers=login(FARAI)).json()
    assert len(r["penalties"]) == 1


def test_curious_buyer_without_a_sale_is_not_penalised(client, login):
    r = client.post("/api/vehicles/search", json={"query": HILUX}, headers=login(NYASHA)).json()
    assert r["ownership"] == {"verified": False, "message": "Not the registered owner", "penalty": None}


# ---------- full transfer flow ----------
def make_transfer(client, login, seller=TENDAI, buyer=NYASHA, plate=HILUX, when=None):
    when = when or (date.today() - timedelta(days=2)).isoformat()
    r = client.post("/api/transfers", headers=login(seller),
                    json={"vehicle": plate, "seller_id": seller, "buyer_id": buyer, "sale_date": when})
    assert r.status_code == 201, r.text
    return r.json()["transfer_id"]


def upload_all(client, login, tid, who=NYASHA):
    for kind in ("national_id", "proof_of_residence", "affidavit", "sale_agreement"):
        r = client.post(f"/api/transfers/{tid}/documents", headers=login(who), data={"doc_type": kind},
                        files={"file": (f"{kind}.pdf", b"%PDF-1.4 demo", "application/pdf")})
        assert r.status_code == 201, r.text


def test_happy_path_transfer_to_certificate_and_scan(client, login):
    tid = make_transfer(client, login)
    upload_all(client, login, tid)
    assert client.post(f"/api/transfers/{tid}/submit", headers=login(NYASHA)).status_code == 200
    admin = login(ADMIN)
    detail = client.get(f"/api/transfers/{tid}", headers=admin).json()
    for d in detail["documents"]:
        assert client.post(f"/api/documents/{d['doc_id']}/verify", headers=admin).status_code == 200
    r = client.post(f"/api/transfers/{tid}/approve", headers=admin)
    assert r.status_code == 200, r.text
    cert_id = r.json()["certificate_id"]

    # register updated, certificate issued
    after = client.post("/api/vehicles/search", json={"query": HILUX}, headers=login(NYASHA)).json()
    assert after["ownership"]["verified"] is True
    cert = client.get(f"/api/certificates/{cert_id}", headers=login(NYASHA)).json()
    assert cert["new_owner"]["national_id"] == NYASHA
    svg = client.get(f"/api/certificates/{cert_id}/barcode.svg", headers=login(NYASHA))
    assert svg.status_code == 200 and b"<svg" in svg.content

    # officer scans the barcode (FR14)
    scan = client.get(f"/api/scan/{cert['barcode']}", headers=login(OFFICER)).json()
    assert scan["valid"] and scan["current"]
    assert not client.get("/api/scan/TO000001-FAKE-AAAAAA", headers=login(OFFICER)).json()["valid"]

    log = client.get("/api/audit", headers=admin).json()
    assert any(e["action"] == "approve" and e["actor"] == ADMIN for e in log)


def test_scan_flags_old_certificate_after_a_later_sale(client, login, ):
    tid = make_transfer(client, login)
    upload_all(client, login, tid)
    client.post(f"/api/transfers/{tid}/submit", headers=login(NYASHA))
    admin = login(ADMIN)
    for d in client.get(f"/api/transfers/{tid}", headers=admin).json()["documents"]:
        client.post(f"/api/documents/{d['doc_id']}/verify", headers=admin)
    cert_id = client.post(f"/api/transfers/{tid}/approve", headers=admin).json()["certificate_id"]
    code = client.get(f"/api/certificates/{cert_id}", headers=login(NYASHA)).json()["barcode"]
    # Nyasha is now the owner and sells on
    t2 = make_transfer(client, login, seller=NYASHA, buyer=FARAI)
    upload_all(client, login, t2, who=FARAI)
    client.post(f"/api/transfers/{t2}/submit", headers=login(FARAI))
    for d in client.get(f"/api/transfers/{t2}", headers=admin).json()["documents"]:
        client.post(f"/api/documents/{d['doc_id']}/verify", headers=admin)
    assert client.post(f"/api/transfers/{t2}/approve", headers=admin).status_code == 200
    scan = client.get(f"/api/scan/{code}", headers=login(OFFICER)).json()
    assert scan["valid"] and scan["current"] is False


def test_submission_blocked_by_missing_documents(client, login):
    tid = make_transfer(client, login)
    r = client.post(f"/api/transfers/{tid}/submit", headers=login(TENDAI))
    assert r.status_code == 422 and "Missing" in r.json()["detail"]


def test_submission_blocked_by_debts_and_expired_licence(client, login):
    tid = make_transfer(client, login, seller=RUDO, buyer=NYASHA, plate="ADZ 5678")
    upload_all(client, login, tid)
    detail = client.get(f"/api/transfers/{tid}", headers=login(RUDO)).json()
    failed = {c["key"] for c in detail["checks"] if not c["ok"]}
    assert failed == {"debts"}                       # licence is expiring, not expired
    assert client.post(f"/api/transfers/{tid}/submit", headers=login(RUDO)).status_code == 422
    # Clearing the debt unblocks it
    debt_id = client.post("/api/vehicles/search", json={"query": "ADZ 5678"}, headers=login(RUDO)).json()["debts"][0]["debt_id"]
    assert client.post(f"/api/admin/debts/{debt_id}/pay", headers=login(ADMIN)).status_code == 200
    assert client.post(f"/api/transfers/{tid}/submit", headers=login(RUDO)).status_code == 200


def test_rejection_needs_reason_and_leaves_the_register_alone(client, login):
    tid = make_transfer(client, login)
    upload_all(client, login, tid)
    client.post(f"/api/transfers/{tid}/submit", headers=login(NYASHA))
    admin = login(ADMIN)
    assert client.post(f"/api/transfers/{tid}/reject", json={"reason": "  "}, headers=admin).status_code == 422
    assert client.post(f"/api/transfers/{tid}/reject", json={"reason": "Affidavit unsigned"}, headers=admin).status_code == 200
    seen = client.get(f"/api/transfers/{tid}", headers=login(NYASHA)).json()
    assert seen["status"] == "rejected" and seen["reason"] == "Affidavit unsigned"
    owner = client.post("/api/vehicles/search", json={"query": HILUX}, headers=login(TENDAI)).json()
    assert owner["ownership"]["verified"] is True


def test_cannot_approve_with_unverified_documents(client, login):
    tid = make_transfer(client, login)
    upload_all(client, login, tid)
    client.post(f"/api/transfers/{tid}/submit", headers=login(NYASHA))
    r = client.post(f"/api/transfers/{tid}/approve", headers=login(ADMIN))
    assert r.status_code == 422 and "Verify every document" in r.json()["detail"]


def test_open_penalty_blocks_approval_until_paid(client, login):
    # Farai has a 7-month-old declared sale on ACV 9012. Searching assesses the penalty.
    client.post("/api/vehicles/search", json={"query": "ACV 9012"}, headers=login(FARAI))
    tid = 1  # the seeded demo transfer
    upload_all(client, login, tid, who=FARAI)
    assert client.post(f"/api/transfers/{tid}/submit", headers=login(FARAI)).status_code == 422


# ---------- access control ----------
def test_strangers_cannot_see_an_application_or_its_documents(client, login):
    tid = make_transfer(client, login)
    upload_all(client, login, tid)
    assert client.get(f"/api/transfers/{tid}", headers=login(RUDO)).status_code == 404
    assert client.get(f"/api/transfers/{tid}", headers=login(OFFICER)).status_code == 404
    doc = client.get(f"/api/transfers/{tid}", headers=login(TENDAI)).json()["documents"][0]["doc_id"]
    assert client.get(f"/api/documents/{doc}/file", headers=login(RUDO)).status_code == 404
    assert client.get(f"/api/documents/{doc}/file", headers=login(NYASHA)).status_code == 200


def test_only_admin_can_approve_and_report(client, login):
    assert client.post("/api/transfers/1/approve", headers=login(TENDAI)).status_code == 403
    assert client.get("/api/reports", headers=login(OFFICER)).status_code == 403
    assert client.get("/api/reports", headers=login(ADMIN)).status_code == 200


def test_cannot_sell_a_car_you_do_not_own(client, login):
    r = client.post("/api/transfers", headers=login(RUDO), json={
        "vehicle": HILUX, "seller_id": RUDO, "buyer_id": NYASHA,
        "sale_date": date.today().isoformat()})
    assert r.status_code == 422


def test_upload_rejects_bad_type(client, login):
    tid = make_transfer(client, login)
    r = client.post(f"/api/transfers/{tid}/documents", headers=login(NYASHA), data={"doc_type": "affidavit"},
                    files={"file": ("virus.exe", b"MZ", "application/octet-stream")})
    assert r.status_code == 422


def test_penalty_recalculation_grows_with_time(client, login, monkeypatch):
    client.post("/api/vehicles/search", json={"query": "ACV 9012"}, headers=login(FARAI))
    import app.services as s
    real = s.calculate_penalty
    monkeypatch.setattr(s, "calculate_penalty", lambda sd, today=None: real(sd, date.today() + timedelta(days=62)))
    assert client.post("/api/admin/penalties/recalculate", headers=login(ADMIN)).json()["updated"] == 1


def test_reports(client, login):
    r = client.get("/api/reports", headers=login(ADMIN)).json()
    assert r["transfers_by_status"].get("draft") == 1 and r["unpaid_debts"][0]["type"] == "traffic fine"
