"""SQLite persistence layer for places cache, inventory, and bookings."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "bookings.db"

HOSPITALS: list[str] = [
    "City General Hospital",
    "Apollo Care Hospital",
    "Metro Health Institute",
]

DEPARTMENTS: list[str] = [
    "Cardiology",
    "Dermatology",
    "General Medicine",
    "Orthopedics",
    "Pediatrics",
]

DAILY_TIME_SLOTS: list[str] = [
    "09:00 - 10:00",
    "10:00 - 11:00",
    "11:00 - 12:00",
    "12:00 - 13:00",
    "14:00 - 15:00",
    "15:00 - 16:00",
    "16:00 - 17:00",
]

ROOM_CLASS_CAPACITY: dict[str, int] = {
    "Standard": 4,
    "Deluxe": 3,
    "Suite": 2,
}

ROOM_CLASS_PRICE_USD: dict[str, int] = {
    "Standard": 75,
    "Deluxe": 120,
    "Suite": 210,
}

CABIN_CLASS_CAPACITY: dict[str, int] = {
    "economy": 12,
    "premium_economy": 6,
    "business": 4,
    "first": 2,
}


def get_db_path() -> Path:
    """Return the configured SQLite database path."""
    override = os.getenv("BOOKING_DB_PATH")
    return Path(override) if override else DEFAULT_DB_PATH


def get_connection() -> sqlite3.Connection:
    """Open a SQLite connection with row factory and ensure schema exists."""
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    _init_schema(conn)
    return conn


def _init_schema(conn: sqlite3.Connection) -> None:
    """Create tables if they do not exist and run lightweight column migrations."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS hotel_bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_ref TEXT UNIQUE NOT NULL,
            city TEXT NOT NULL,
            hotel_name TEXT NOT NULL,
            room_class TEXT NOT NULL DEFAULT 'Standard',
            check_in_date TEXT NOT NULL,
            check_out_date TEXT NOT NULL DEFAULT '',
            nights INTEGER NOT NULL,
            guest_name TEXT NOT NULL,
            temperature_c REAL NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS hospital_appointments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_ref TEXT UNIQUE NOT NULL,
            hospital TEXT NOT NULL,
            department TEXT NOT NULL,
            appointment_date TEXT NOT NULL,
            appointment_time TEXT NOT NULL,
            patient_name TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(hospital, department, appointment_date, appointment_time)
        );

        CREATE TABLE IF NOT EXISTS flight_bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_ref TEXT UNIQUE NOT NULL,
            flight_number TEXT NOT NULL,
            airline TEXT NOT NULL,
            origin TEXT NOT NULL,
            destination TEXT NOT NULL,
            departure_date TEXT NOT NULL,
            departure_time TEXT NOT NULL,
            arrival_time TEXT NOT NULL,
            cabin_class TEXT NOT NULL,
            passenger_name TEXT NOT NULL,
            price REAL NOT NULL,
            currency TEXT NOT NULL DEFAULT 'USD',
            source TEXT NOT NULL DEFAULT 'hybrid_schedule',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS cached_places (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            city_key TEXT NOT NULL,
            category TEXT NOT NULL,
            name TEXT NOT NULL,
            address TEXT NOT NULL DEFAULT '',
            latitude REAL,
            longitude REAL,
            source TEXT NOT NULL DEFAULT 'openstreetmap',
            fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_cached_places_lookup
            ON cached_places (city_key, category);
        """
    )
    # Migrate older hotel_bookings tables created before room_class existed
    cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(hotel_bookings)").fetchall()
    }
    if "room_class" not in cols:
        conn.execute(
            "ALTER TABLE hotel_bookings ADD COLUMN room_class TEXT NOT NULL DEFAULT 'Standard'"
        )
    if "check_out_date" not in cols:
        conn.execute(
            "ALTER TABLE hotel_bookings ADD COLUMN check_out_date TEXT NOT NULL DEFAULT ''"
        )
    conn.commit()


def get_cached_places(city_key: str, category: str) -> list[dict[str, Any]]:
    """Fetch cached real hotels or hospitals for a normalized city key (ignoring stale fallbacks)."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT name, address, latitude, longitude, source
            FROM cached_places
            WHERE city_key = ? AND category = ? AND source != 'fallback'
            ORDER BY id ASC
            """,
            (city_key.lower().strip(), category.lower().strip()),
        ).fetchall()
        return [dict(row) for row in rows]


def add_cached_place(
    city_key: str,
    category: str,
    place: dict[str, Any],
) -> None:
    """Append a single verified place into cache if not already present."""
    normalized_city = city_key.lower().strip()
    normalized_cat = category.lower().strip()
    with get_connection() as conn:
        existing = conn.execute(
            """
            SELECT id FROM cached_places
            WHERE city_key = ? AND category = ? AND lower(name) = lower(?)
            """,
            (normalized_city, normalized_cat, place["name"]),
        ).fetchone()
        if existing is None:
            conn.execute(
                """
                INSERT INTO cached_places (city_key, category, name, address, latitude, longitude, source)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    normalized_city,
                    normalized_cat,
                    place["name"],
                    place.get("address", ""),
                    place.get("latitude"),
                    place.get("longitude"),
                    place.get("source", "openstreetmap"),
                ),
            )
            conn.commit()


def save_cached_places(
    city_key: str,
    category: str,
    places: list[dict[str, Any]],
) -> None:
    """Replace cached places for a city and category."""
    normalized_city = city_key.lower().strip()
    normalized_cat = category.lower().strip()
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM cached_places WHERE city_key = ? AND category = ?",
            (normalized_city, normalized_cat),
        )
        conn.executemany(
            """
            INSERT INTO cached_places (city_key, category, name, address, latitude, longitude, source)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    normalized_city,
                    normalized_cat,
                    p["name"],
                    p.get("address", ""),
                    p.get("latitude"),
                    p.get("longitude"),
                    p.get("source", "openstreetmap"),
                )
                for p in places
            ],
        )
        conn.commit()


def list_known_hospital_names(city_key: str | None = None) -> list[str]:
    """Return cached OSM hospital names (optionally filtered by city) plus default catalog."""
    with get_connection() as conn:
        if city_key:
            rows = conn.execute(
                "SELECT DISTINCT name FROM cached_places WHERE category = 'hospital' AND city_key = ?",
                (city_key.lower().strip(),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT DISTINCT name FROM cached_places WHERE category = 'hospital'"
            ).fetchall()
        cached_names = [row["name"] for row in rows]

    combined: list[str] = []
    seen: set[str] = set()
    for name in [*cached_names, *HOSPITALS]:
        key = name.lower()
        if key not in seen:
            seen.add(key)
            combined.append(name)
    return combined


def get_booked_room_count(
    city: str,
    hotel_name: str,
    check_in_date: str,
    room_class: str,
) -> int:
    """Return number of booked rooms for a hotel, check-in date, and room class."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM hotel_bookings
            WHERE lower(city) = lower(?)
              AND lower(hotel_name) = lower(?)
              AND check_in_date = ?
              AND lower(room_class) = lower(?)
            """,
            (city, hotel_name, check_in_date, room_class),
        ).fetchone()
        return int(row["cnt"]) if row else 0


def create_hotel_booking(
    city: str,
    hotel_name: str,
    check_in_date: str,
    nights: int,
    guest_name: str,
    temperature_c: float,
    room_class: str = "Standard",
    check_out_date: str = "",
) -> dict[str, Any]:
    """Insert a hotel booking and return the saved record."""
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO hotel_bookings
                (booking_ref, city, hotel_name, room_class, check_in_date, check_out_date, nights, guest_name, temperature_c)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("PENDING", city, hotel_name, room_class, check_in_date, check_out_date, nights, guest_name, temperature_c),
        )
        row_id = cursor.lastrowid
        booking_ref = f"HTL-{row_id:04d}"
        conn.execute(
            "UPDATE hotel_bookings SET booking_ref = ? WHERE id = ?",
            (booking_ref, row_id),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM hotel_bookings WHERE id = ?",
            (row_id,),
        ).fetchone()
        return dict(row)


def get_booked_appointment_slots(
    hospital: str,
    department: str,
    appointment_date: str,
) -> list[str]:
    """Return already booked time slots for a hospital, department, and date."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT appointment_time
            FROM hospital_appointments
            WHERE lower(hospital) = lower(?)
              AND lower(department) = lower(?)
              AND appointment_date = ?
            """,
            (hospital, department, appointment_date),
        ).fetchall()
        return [row["appointment_time"] for row in rows]


def create_appointment_booking(
    hospital: str,
    department: str,
    appointment_date: str,
    appointment_time: str,
    patient_name: str,
) -> dict[str, Any]:
    """Insert a hospital appointment and return the saved record."""
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO hospital_appointments
                (booking_ref, hospital, department, appointment_date, appointment_time, patient_name)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("PENDING", hospital, department, appointment_date, appointment_time, patient_name),
        )
        row_id = cursor.lastrowid
        booking_ref = f"APT-{row_id:04d}"
        conn.execute(
            "UPDATE hospital_appointments SET booking_ref = ? WHERE id = ?",
            (booking_ref, row_id),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM hospital_appointments WHERE id = ?",
            (row_id,),
        ).fetchone()
        return dict(row)


def get_booked_flight_seats(
    flight_number: str,
    departure_date: str,
    cabin_class: str,
) -> int:
    """Return booked seat count for a flight number, date, and cabin class."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM flight_bookings
            WHERE lower(flight_number) = lower(?)
              AND departure_date = ?
              AND lower(cabin_class) = lower(?)
            """,
            (flight_number, departure_date, cabin_class),
        ).fetchone()
        return int(row["cnt"]) if row else 0


def create_flight_booking(
    flight_number: str,
    airline: str,
    origin: str,
    destination: str,
    departure_date: str,
    departure_time: str,
    arrival_time: str,
    cabin_class: str,
    passenger_name: str,
    price: float,
    currency: str = "USD",
    source: str = "hybrid_schedule",
) -> dict[str, Any]:
    """Insert a flight booking and return the saved record."""
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO flight_bookings
                (booking_ref, flight_number, airline, origin, destination,
                 departure_date, departure_time, arrival_time, cabin_class,
                 passenger_name, price, currency, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "PENDING",
                flight_number,
                airline,
                origin,
                destination,
                departure_date,
                departure_time,
                arrival_time,
                cabin_class,
                passenger_name,
                price,
                currency,
                source,
            ),
        )
        row_id = cursor.lastrowid
        booking_ref = f"FLT-{row_id:04d}"
        conn.execute(
            "UPDATE flight_bookings SET booking_ref = ? WHERE id = ?",
            (booking_ref, row_id),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM flight_bookings WHERE id = ?",
            (row_id,),
        ).fetchone()
        return dict(row)


def list_all_bookings() -> dict[str, list[dict[str, Any]]]:
    """Return all hotel bookings, flight bookings, and hospital appointments."""
    with get_connection() as conn:
        hotels = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM hotel_bookings ORDER BY id DESC"
            ).fetchall()
        ]
        flights = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM flight_bookings ORDER BY id DESC"
            ).fetchall()
        ]
        appointments = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM hospital_appointments ORDER BY id DESC"
            ).fetchall()
        ]
        return {
            "hotel_bookings": hotels,
            "flight_bookings": flights,
            "hospital_appointments": appointments,
        }
