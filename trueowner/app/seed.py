"""Demo data. ZINARA and insurer records are simulated, as the design states."""
from datetime import date, timedelta
from decimal import Decimal

from .db import Base, SessionLocal, engine
from .models import Debt, Insurance, Licence, Person, Vehicle
from .security import hash_password

DEMO_PASSWORD = "Passw0rd!"
today = date.today


def months_ago(n: int) -> date:
    d = today()
    y, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    return date(y, m + 1, min(d.day, 28))


def seed(db) -> None:
    pw = hash_password(DEMO_PASSWORD)
    people = [
        ("63-000001A00", "Chipo Admin", "admin", "CVR Office, Harare"),
        ("63-000002B00", "Tafara Officer", "officer", "ZRP Traffic, Harare"),
        ("63-123456A42", "Tendai Moyo", "owner", "12 Samora Machel Ave, Harare"),
        ("63-234567B21", "Rudo Chikafu", "owner", "8 Fife Ave, Harare"),
        ("63-345678C33", "Farai Ncube", "buyer", "44 Josiah Tongogara St, Bulawayo"),
        ("63-456789D44", "Nyasha Dube", "buyer", "5 Herbert Chitepo St, Mutare"),
    ]
    for nid, name, role, addr in people:
        db.add(Person(national_id=nid, full_name=name, role=role, address=addr,
                      phone="0771000000", password_hash=pw))
    db.flush()
    cars = [  # vin, plate, make, model, year, owner
        ("JTFHX02P800123456", "AEX 1234", "Toyota", "Hilux", 2016, "63-123456A42"),
        ("JHMGE8H30DC000789", "ADZ 5678", "Honda", "Fit", 2013, "63-234567B21"),
        ("MNTBBUD22Z0034567", "ACV 9012", "Nissan", "NP200", 2012, "63-123456A42"),
    ]
    for vin, plate, make, model, year, owner in cars:
        db.add(Vehicle(vin=vin, plate=plate, make=make, model=model, year=year, owner_id=owner))
    db.flush()
    # AEX 1234: clean, ready to transfer
    db.add_all([Licence(vin=cars[0][0], issue_date=today() - timedelta(days=100), expiry_date=today() + timedelta(days=265)),
                Insurance(vin=cars[0][0], insurer="Old Mutual", expiry_date=today() + timedelta(days=200))])
    # ADZ 5678: unpaid fine, licence about to expire
    db.add_all([Licence(vin=cars[1][0], issue_date=today() - timedelta(days=350), expiry_date=today() + timedelta(days=12)),
                Insurance(vin=cars[1][0], insurer="Zimnat", expiry_date=today() + timedelta(days=120)),
                Debt(vin=cars[1][0], type="traffic fine", amount=Decimal("30.00"), due_date=today() - timedelta(days=20))])
    # ACV 9012: sold months ago, still in the seller's name (see demo_transfer below)
    db.add_all([Licence(vin=cars[2][0], issue_date=today() - timedelta(days=60), expiry_date=today() + timedelta(days=305)),
                Insurance(vin=cars[2][0], insurer="First Mutual", expiry_date=today() + timedelta(days=150))])
    db.commit()


def demo_transfer(db) -> None:
    from .models import Transfer
    db.add(Transfer(vin="MNTBBUD22Z0034567", seller_id="63-123456A42", buyer_id="63-345678C33",
                    sale_date=months_ago(7), created_by="63-345678C33"))
    db.commit()


if __name__ == "__main__":
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if db.get(Person, "63-000001A00"):
            print("Already seeded.")
        else:
            seed(db)
            demo_transfer(db)
            print("Seeded. All demo accounts use the password:", DEMO_PASSWORD)
            print("  admin    63-000001A00\n  officer  63-000002B00\n  owner    63-123456A42 (Tendai)\n"
                  "  owner    63-234567B21 (Rudo)\n  buyer    63-345678C33 (Farai)\n  buyer    63-456789D44 (Nyasha)")
