"""Aarav's account, set up the way a test needs it, and a record of everything that changes in it.

It writes straight to the database as the owner, so it refuses to touch anything but a database on this machine.
"""

import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from sevak_agent import times

OWNER_DATABASE = os.environ.get(
    "SEVAK_TEST_OWNER_DATABASE_URL", "postgresql://postgres:ci-only@127.0.0.1:55432/sevak_db"
)
CUSTOMER = 1  # Aarav Sharma, user 1
EMAIL, PASSWORD = "aarav.sharma@gmail.com", "Demo@1234"  # The public demo login
PROVIDERS = {"ravi": 1, "sunita": 2}
ADDRESSES = {"home": 1, "office": 2}


@dataclass(frozen=True)
class Item:
    provider: str
    service_id: int
    variant_id: int | None
    price: int
    minutes: int


ITEMS = {
    "fan": Item("ravi", 1, 1, 200, 30),
    "fan_premium": Item("ravi", 1, 2, 350, 45),
    "wiring": Item("ravi", 2, None, 2600, 60),
    "clean1": Item("sunita", 3, 3, 1500, 120),
    "clean2": Item("sunita", 3, 4, 2200, 180),
    "clean3": Item("sunita", 3, 5, 3000, 240),
    "kitchen": Item("sunita", 4, None, 500, 60),
}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def connect() -> psycopg.Connection:
    if conninfo_to_dict(OWNER_DATABASE).get("host") not in ("localhost", "127.0.0.1"):
        raise SystemExit("The tests and evals change data freely, so they run only against a local database.")
    return psycopg.connect(
        OWNER_DATABASE, row_factory=dict_row, options="-c search_path=sevak", connect_timeout=10
    )


def day_of(token: str) -> date:
    """tue1 is the first Tuesday at least two days from now, tue2 the one after."""
    name, week = token[:3], int(token[3:])
    first = times.now().date() + timedelta(days=2)
    return first + timedelta(days=(DAYS.index(name) - first.weekday()) % 7 + 7 * (week - 1))


def moment_of(token: str) -> datetime:
    """'tue1 10:00', '+1h' or '-3d'."""
    relative = re.fullmatch(r"([+-]\d+)([hd])", token)
    if relative:
        amount = int(relative[1])
        shift = timedelta(hours=amount) if relative[2] == "h" else timedelta(days=amount)
        return times.now().replace(second=0, microsecond=0) + shift
    day, clock = token.split()
    return datetime.fromisoformat(f"{day_of(day)}T{clock}").replace(tzinfo=times.IST)


def reset(db: psycopg.Connection) -> None:
    """An empty account, and no bookings in the way with either provider. The demo's prices come back too."""
    booked = "(SELECT booking_id FROM bookings WHERE customer_id = %(customer)s OR scheduled_end > now())"
    for statement in (
        f"DELETE FROM refunds WHERE payment_id IN (SELECT payment_id FROM payments WHERE booking_id IN {booked})",
        f"DELETE FROM cancellations WHERE booking_id IN {booked}",
        f"DELETE FROM complaints WHERE booking_id IN {booked}",
        f"DELETE FROM service_reviews WHERE booking_id IN {booked}",
        f"DELETE FROM provider_reviews WHERE booking_id IN {booked}",
        f"DELETE FROM payments WHERE booking_id IN {booked}",
        f"DELETE FROM bookings WHERE booking_id IN {booked}",
        "DELETE FROM agent.conversations WHERE user_id = %(customer)s",
        "UPDATE provider_services SET price = 500 WHERE provider_id = 2 AND service_id = 4",
    ):
        db.execute(statement, {"customer": CUSTOMER})
    db.commit()


def add_booking(
    db: psycopg.Connection,
    items: list[str],
    at: datetime,
    status: str = "confirmed",
    *,
    customer: int = CUSTOMER,
    paid: bool = False,
    notes: str | None = None,
) -> int:
    chosen = [ITEMS[name] for name in items]
    total = sum(item.price for item in chosen)
    end = at + timedelta(minutes=sum(item.minutes for item in chosen))
    with db.transaction():  # The items must be there when the booking is committed
        booking_id = db.execute(
            "INSERT INTO bookings (customer_id, provider_id, location_id, scheduled_start, scheduled_end, status,"
            " subtotal, discount, total_amount, special_instructions)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, 0, %s, %s) RETURNING booking_id",
            (customer, PROVIDERS[chosen[0].provider], ADDRESSES["home"], at, end, status, total, total, notes),
        ).fetchone()["booking_id"]
        for number, item in enumerate(chosen, 1):
            db.execute(
                "INSERT INTO booking_items (booking_id, item_no, service_id, variant_id, quantity, unit_price)"
                " VALUES (%s, %s, %s, %s, 1, %s)",
                (booking_id, number, item.service_id, item.variant_id, item.price),
            )
        if paid:
            db.execute(
                "INSERT INTO payments (booking_id, payment_method, status, amount, gateway_ref, paid_at)"
                " VALUES (%s, 'UPI', 'success', %s, %s, now())",
                (booking_id, total, f"TEST_{booking_id}"),
            )
    return booking_id
