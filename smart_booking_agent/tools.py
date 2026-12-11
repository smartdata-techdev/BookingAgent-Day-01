"""Function tools for the Smart Booking Agent (hotels, flights, hospitals)."""

from __future__ import annotations

import os
import re
from datetime import date as dt_date
from datetime import datetime, timedelta
from typing import Any

import httpx

from . import db, providers

HOTEL_MAX_TEMP_C = 15.0
MAX_BOOKING_DAYS_AHEAD = 15

_MOCK_CITY_TEMPS_C: dict[str, float] = {
    "shimla": 8.5,
    "manali": 4.2,
    "leh": -3.0,
    "zurich": 5.5,
    "london": 11.0,
    "tokyo": 13.5,
    "delhi": 22.0,
    "mumbai": 29.5,
    "bengaluru": 23.5,
    "bangalore": 23.5,
    "pune": 24.0,
    "mohali": 18.0,
    "dubai": 31.0,
}


def get_booking_date_bounds() -> tuple[dt_date, dt_date]:
    """Return inclusive (min_date, max_date) covering today through the next 15 days."""
    today = dt_date.today()
    return today, today + timedelta(days=MAX_BOOKING_DAYS_AHEAD)


def _validate_date(date_str: str) -> str | None:
    """Validate and normalize YYYY-MM-DD date strings."""
    cleaned = date_str.strip()
    try:
        parsed = datetime.strptime(cleaned, "%Y-%m-%d")
        return parsed.strftime("%Y-%m-%d")
    except ValueError:
        return None


def _validate_booking_date(date_str: str, label: str = "date") -> tuple[str | None, str | None]:
    """Validate YYYY-MM-DD format and enforce the next-15-days booking window."""
    normalized = _validate_date(date_str)
    if not normalized:
        return None, f"Invalid {label} '{date_str}'. Please use YYYY-MM-DD format."

    target = datetime.strptime(normalized, "%Y-%m-%d").date()
    min_d, max_d = get_booking_date_bounds()
    if target < min_d or target > max_d:
        return (
            None,
            f"{label.capitalize()} '{normalized}' must be within the next {MAX_BOOKING_DAYS_AHEAD} days "
            f"({min_d.isoformat()} to {max_d.isoformat()}).",
        )
    return normalized, None


def _normalize_time_slot(time_str: str) -> str | None:
    """Normalize a 1-hour slot like '14:00 - 15:00', '14:00-15:00', '14:00', or '9:00'."""
    cleaned = time_str.strip()
    if not cleaned:
        return None

    for slot in db.DAILY_TIME_SLOTS:
        if slot.lower() == cleaned.lower() or slot.replace(" ", "") == cleaned.replace(" ", ""):
            return slot

    match = re.match(r"^(\d{1,2})(?::(\d{2}))?", cleaned)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or "0")
        start_prefix = f"{hour:02d}:{minute:02d}"
        for slot in db.DAILY_TIME_SLOTS:
            if slot.startswith(start_prefix):
                return slot
        # Also match hour start if user typed e.g. '14:00' or '9'
        hour_prefix = f"{hour:02d}:00"
        for slot in db.DAILY_TIME_SLOTS:
            if slot.startswith(hour_prefix):
                return slot

    return None


def _normalize_room_class(room_class: str) -> str | None:
    """Normalize room class to Standard, Deluxe, or Suite."""
    cleaned = room_class.strip().lower()
    if not cleaned:
        return "Standard"
    for option in db.ROOM_CLASS_CAPACITY:
        if option.lower() == cleaned:
            return option
    return None


def _match_catalog_item(value: str, options: list[str]) -> str | None:
    """Resolve an exact or unambiguous partial match from a catalog list."""
    needle = value.strip().lower()
    if not needle:
        return None

    for option in options:
        if option.lower() == needle:
            return option

    partial = [option for option in options if needle in option.lower()]
    if partial:
        return partial[0]
    return None


def get_weather_forecast(
    city: str,
    date: str,
) -> dict[str, Any]:
    """Fetch the forecast temperature (Celsius) for a city on a YYYY-MM-DD date.

    Args:
        city: City name (e.g., 'Shimla', 'Mumbai', 'London').
        date: Target date in YYYY-MM-DD format.
    """
    city_clean = city.strip()
    if not city_clean:
        return {"status": "error", "message": "City name cannot be empty."}

    normalized_date = _validate_date(date)
    if not normalized_date:
        return {
            "status": "error",
            "message": f"Invalid date '{date}'. Please use YYYY-MM-DD format.",
        }

    use_mock = os.getenv("USE_MOCK_WEATHER", "false").strip().lower() == "true"
    if use_mock:
        short_city = city_clean.split(",")[0].strip()
        temp_c = _MOCK_CITY_TEMPS_C.get(
            city_clean.lower(),
            _MOCK_CITY_TEMPS_C.get(short_city.lower(), 18.5),
        )
        return {
            "status": "ok",
            "city": short_city.title(),
            "date": normalized_date,
            "temperature_c": temp_c,
            "min_temp_c": round(temp_c - 2.0, 1),
            "max_temp_c": round(temp_c + 2.0, 1),
            "eligible_for_hotel": temp_c < HOTEL_MAX_TEMP_C,
            "rule": f"Hotel booking requires temperature < {HOTEL_MAX_TEMP_C}°C.",
            "source": "mock_weather",
        }

    short_city = city_clean.split(",")[0].strip()
    candidates = [city_clean]
    if short_city and short_city.lower() != city_clean.lower():
        candidates.append(short_city)

    try:
        with httpx.Client(timeout=10.0) as client:
            place = None
            for query_name in candidates:
                geo_resp = client.get(
                    "https://geocoding-api.open-meteo.com/v1/search",
                    params={
                        "name": query_name,
                        "count": 1,
                        "language": "en",
                        "format": "json",
                    },
                )
                geo_resp.raise_for_status()
                results = geo_resp.json().get("results") or []
                if results:
                    place = results[0]
                    break

            if not place:
                return {
                    "status": "error",
                    "message": f"Could not find geographic coordinates for '{city_clean}'.",
                }

            resolved_city = place.get("name", short_city or city_clean)
            country = place.get("country", "")

            forecast_resp = client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": place["latitude"],
                    "longitude": place["longitude"],
                    "daily": "temperature_2m_min,temperature_2m_max",
                    "timezone": "auto",
                    "start_date": normalized_date,
                    "end_date": normalized_date,
                },
            )
            if forecast_resp.status_code == 400:
                return {
                    "status": "error",
                    "message": (
                        f"Weather forecast is unavailable for {normalized_date}. "
                        "Forecasts are available for the next 15 days."
                    ),
                }
            forecast_resp.raise_for_status()
            forecast_data = forecast_resp.json()

            daily = forecast_data.get("daily") or {}
            mins = daily.get("temperature_2m_min") or []
            maxs = daily.get("temperature_2m_max") or []
            if not mins or not maxs or mins[0] is None or maxs[0] is None:
                return {
                    "status": "error",
                    "message": f"No daily temperature data returned for {resolved_city} on {normalized_date}.",
                }

            min_temp = float(mins[0])
            max_temp = float(maxs[0])
            mean_temp = round((min_temp + max_temp) / 2.0, 1)

            return {
                "status": "ok",
                "city": f"{resolved_city}, {country}".strip(", "),
                "date": normalized_date,
                "temperature_c": mean_temp,
                "min_temp_c": round(min_temp, 1),
                "max_temp_c": round(max_temp, 1),
                "eligible_for_hotel": mean_temp < HOTEL_MAX_TEMP_C,
                "rule": f"Hotel booking requires temperature < {HOTEL_MAX_TEMP_C}°C.",
                "source": "open-meteo",
            }
    except httpx.HTTPError as exc:
        return {
            "status": "error",
            "message": f"Weather service request failed: {exc}",
        }


def _resolve_hotel_dates(
    check_in_date: str,
    check_out_date: str = "",
    nights: int = 1,
) -> tuple[str | None, str | None, int, str | None]:
    """Validate From (check-in) and To (check-out) dates within the 15-day window."""
    norm_in, err = _validate_booking_date(check_in_date, label="check-in date")
    if err or not norm_in:
        return None, None, 0, err

    from_dt = datetime.strptime(norm_in, "%Y-%m-%d").date()
    _, max_d = get_booking_date_bounds()

    if check_out_date.strip():
        norm_out, out_err = _validate_booking_date(check_out_date, label="check-out date")
        if out_err or not norm_out:
            return None, None, 0, out_err
        to_dt = datetime.strptime(norm_out, "%Y-%m-%d").date()
        if to_dt <= from_dt:
            return None, None, 0, "Check-out date must be after the check-in date."
        computed_nights = (to_dt - from_dt).days
        return norm_in, norm_out, computed_nights, None

    if nights < 1:
        return None, None, 0, "Number of nights must be at least 1."

    to_dt = from_dt + timedelta(days=nights)
    if to_dt > max_d:
        return (
            None,
            None,
            0,
            f"Check-out date ({to_dt.isoformat()}) exceeds the 15-day booking window (through {max_d.isoformat()}).",
        )
    return norm_in, to_dt.isoformat(), nights, None


def search_available_hotels(
    city: str,
    check_in_date: str,
    check_out_date: str = "",
    room_class: str = "",
) -> dict[str, Any]:
    """Search real hotels in a city, check room availability by class, and verify weather eligibility.

    Args:
        city: Destination city name.
        check_in_date: Check-in (From) date in YYYY-MM-DD format (next 15 days).
        check_out_date: Optional check-out (To) date in YYYY-MM-DD format (next 15 days).
        room_class: Optional room class filter ('Standard', 'Deluxe', or 'Suite').
    """
    norm_in, norm_out, nights, date_err = _resolve_hotel_dates(
        check_in_date=check_in_date,
        check_out_date=check_out_date,
        nights=1,
    )
    if date_err or not norm_in or not norm_out:
        return {"status": "error", "message": date_err}

    requested_classes = list(db.ROOM_CLASS_CAPACITY.keys())
    if room_class.strip():
        matched_class = _normalize_room_class(room_class)
        if not matched_class:
            return {
                "status": "error",
                "message": f"Invalid room_class '{room_class}'. Choose Standard, Deluxe, or Suite.",
            }
        requested_classes = [matched_class]

    weather = get_weather_forecast(city=city, date=norm_in)
    if weather.get("status") != "ok":
        return weather

    places_res = providers.fetch_real_places(city=city, category="hotel")
    if places_res.get("status") != "ok":
        return places_res

    resolved_city = str(weather["city"])
    hotels_with_inventory: list[dict[str, Any]] = []
    for place in places_res["places"][:6]:
        availability: dict[str, dict[str, Any]] = {}
        for cls in requested_classes:
            booked = db.get_booked_room_count(resolved_city, place["name"], norm_in, cls)
            remaining = max(0, db.ROOM_CLASS_CAPACITY[cls] - booked)
            nightly = db.ROOM_CLASS_PRICE_USD[cls]
            availability[cls] = {
                "available_rooms": remaining,
                "price_per_night_usd": nightly,
                "total_price_usd": nightly * nights,
            }
        hotels_with_inventory.append(
            {
                "hotel_name": place["name"],
                "address": place.get("address", ""),
                "rooms": availability,
            }
        )

    return {
        "status": "ok",
        "city": resolved_city,
        "check_in_date": norm_in,
        "check_out_date": norm_out,
        "nights": nights,
        "temperature_c": weather["temperature_c"],
        "eligible_for_hotel": weather["eligible_for_hotel"],
        "hotels": hotels_with_inventory,
        "source": places_res.get("source", "openstreetmap"),
    }


def book_hotel(
    city: str,
    check_in_date: str,
    check_out_date: str = "",
    nights: int = 1,
    guest_name: str = "Guest",
    hotel_name: str = "",
    room_class: str = "Standard",
) -> dict[str, Any]:
    """Book a hotel room for single or multiple nights (From -> To) within the next 15 days.

    Args:
        city: Destination city for the hotel stay.
        check_in_date: Check-in (From) date in YYYY-MM-DD format.
        check_out_date: Optional check-out (To) date in YYYY-MM-DD format.
        nights: Number of nights if check_out_date is not supplied.
        guest_name: Name of the guest for the reservation.
        hotel_name: Preferred hotel name (optional; uses top real hotel in city if omitted).
        room_class: Room class ('Standard', 'Deluxe', or 'Suite').
    """
    norm_in, norm_out, resolved_nights, date_err = _resolve_hotel_dates(
        check_in_date=check_in_date,
        check_out_date=check_out_date,
        nights=nights,
    )
    if date_err or not norm_in or not norm_out:
        return {"status": "error", "message": date_err}

    normalized_class = _normalize_room_class(room_class)
    if not normalized_class:
        return {
            "status": "error",
            "message": f"Invalid room_class '{room_class}'. Choose Standard, Deluxe, or Suite.",
        }

    weather = get_weather_forecast(city=city, date=norm_in)
    if weather.get("status") != "ok":
        return weather

    temp_c = float(weather["temperature_c"])
    resolved_city = str(weather["city"])

    if temp_c >= HOTEL_MAX_TEMP_C:
        return {
            "status": "rejected",
            "city": resolved_city,
            "check_in_date": norm_in,
            "check_out_date": norm_out,
            "temperature_c": temp_c,
            "reason": (
                f"Hotel booking not allowed: forecast temperature in {resolved_city} on "
                f"{norm_in} is {temp_c}°C, which is not below {HOTEL_MAX_TEMP_C}°C."
            ),
        }

    chosen_hotel = hotel_name.strip()
    if not chosen_hotel:
        places_res = providers.fetch_real_places(city=city, category="hotel")
        if places_res.get("status") == "ok" and places_res.get("places"):
            chosen_hotel = places_res["places"][0]["name"]
        else:
            chosen_hotel = f"{resolved_city.split(',')[0]} Alpine Residency"

    booked_count = db.get_booked_room_count(
        resolved_city, chosen_hotel, norm_in, normalized_class
    )
    remaining = db.ROOM_CLASS_CAPACITY[normalized_class] - booked_count
    if remaining <= 0:
        return {
            "status": "unavailable",
            "message": (
                f"No {normalized_class} rooms remaining at {chosen_hotel} on {norm_in}. "
                "Please choose another room class or hotel."
            ),
        }

    guest = guest_name.strip() or "Guest"
    booking = db.create_hotel_booking(
        city=resolved_city,
        hotel_name=chosen_hotel,
        check_in_date=norm_in,
        check_out_date=norm_out,
        nights=resolved_nights,
        guest_name=guest,
        temperature_c=temp_c,
        room_class=normalized_class,
    )

    return {
        "status": "confirmed",
        "booking": booking,
        "remaining_rooms_in_class": remaining - 1,
        "message": (
            f"Booked {normalized_class} room at {chosen_hotel} in {resolved_city} from "
            f"{norm_in} to {norm_out} ({resolved_nights} night(s), forecast {temp_c}°C). "
            f"Reference: {booking['booking_ref']}."
        ),
    }


def search_hospitals(city: str, hospital_query: str = "") -> dict[str, Any]:
    """Find real hospitals in a city (or look up a specific hospital name) using OpenStreetMap.

    Args:
        city: City name to search for hospitals (e.g., 'Mohali', 'Pune', 'London').
        hospital_query: Optional specific hospital name to search for in that city.
    """
    if hospital_query.strip():
        specific = providers.search_specific_place(hospital_query, city=city, category="hospital")
        base = providers.fetch_real_places(city=city, category="hospital")
        hospitals_list = list(base.get("places") or []) if base.get("status") == "ok" else []
        if specific and all(h["name"].lower() != specific["name"].lower() for h in hospitals_list):
            hospitals_list.insert(0, specific)
        if hospitals_list:
            return {
                "status": "ok",
                "city": base.get("city", city.title()),
                "hospitals": hospitals_list[:8],
                "departments": db.DEPARTMENTS,
                "daily_time_slots": db.DAILY_TIME_SLOTS,
                "source": specific["source"] if specific else base.get("source", "openstreetmap"),
            }

    places_res = providers.fetch_real_places(city=city, category="hospital")
    if places_res.get("status") != "ok":
        return places_res

    return {
        "status": "ok",
        "city": places_res["city"],
        "hospitals": places_res["places"][:8],
        "departments": db.DEPARTMENTS,
        "daily_time_slots": db.DAILY_TIME_SLOTS,
        "source": places_res.get("source", "openstreetmap"),
    }


def list_hospitals_and_departments() -> dict[str, Any]:
    """List known hospitals, medical departments, and 1-hour daily time slots."""
    return {
        "hospitals": db.list_known_hospital_names(),
        "departments": db.DEPARTMENTS,
        "daily_time_slots": db.DAILY_TIME_SLOTS,
    }


def check_appointment_slots(
    hospital: str,
    department: str,
    date: str,
    city: str = "",
) -> dict[str, Any]:
    """Check available 1-hour appointment slots for a hospital, department, and date (next 15 days).

    Args:
        hospital: Hospital name.
        department: Medical department name.
        date: Appointment date in YYYY-MM-DD format.
        city: Optional city name to fetch/match real local hospitals.
    """
    if city.strip():
        providers.fetch_real_places(city=city, category="hospital")
        short_city = city.split(",")[0].strip().lower()
        candidates = db.list_known_hospital_names(city_key=short_city)
    else:
        candidates = db.list_known_hospital_names()

    matched_hospital = _match_catalog_item(hospital, candidates)
    if not matched_hospital and city.strip():
        specific = providers.search_specific_place(hospital, city=city, category="hospital")
        if specific:
            matched_hospital = specific["name"]

    if not matched_hospital:
        return {
            "status": "error",
            "message": (
                f"Unknown hospital '{hospital}'. Try `search_hospitals(city)` first or pick from: "
                f"{', '.join(candidates[:6])}."
            ),
        }

    matched_department = _match_catalog_item(department, db.DEPARTMENTS)
    if not matched_department:
        return {
            "status": "error",
            "message": f"Unknown department '{department}'. Supported departments: {', '.join(db.DEPARTMENTS)}.",
        }

    normalized_date, date_err = _validate_booking_date(date, label="appointment date")
    if date_err or not normalized_date:
        return {"status": "error", "message": date_err}

    booked = set(db.get_booked_appointment_slots(matched_hospital, matched_department, normalized_date))
    available = [slot for slot in db.DAILY_TIME_SLOTS if slot not in booked]

    return {
        "status": "ok",
        "hospital": matched_hospital,
        "department": matched_department,
        "date": normalized_date,
        "available_slots": available,
        "booked_slots": sorted(booked),
    }


def book_appointment(
    hospital: str,
    department: str,
    date: str,
    time: str,
    patient_name: str = "Guest",
    city: str = "",
) -> dict[str, Any]:
    """Book a 1-hour hospital appointment slot within the next 15 days.

    Args:
        hospital: Hospital name.
        department: Medical department name.
        date: Appointment date in YYYY-MM-DD format.
        time: 1-hour time slot (e.g., '14:00 - 15:00' or '14:00').
        patient_name: Name of the patient.
        city: Optional city name where the hospital is located.
    """
    slots_info = check_appointment_slots(
        hospital=hospital,
        department=department,
        date=date,
        city=city,
    )
    if slots_info.get("status") != "ok":
        return slots_info

    normalized_slot = _normalize_time_slot(time)
    if not normalized_slot:
        return {
            "status": "error",
            "message": (
                f"Invalid time slot '{time}'. Available 1-hour slots are: "
                f"{', '.join(db.DAILY_TIME_SLOTS)}."
            ),
            "available_slots": slots_info["available_slots"],
        }

    if normalized_slot not in slots_info["available_slots"]:
        return {
            "status": "unavailable",
            "message": (
                f"Slot {normalized_slot} at {slots_info['hospital']} ({slots_info['department']}) "
                f"on {slots_info['date']} is already booked."
            ),
            "available_slots": slots_info["available_slots"],
        }

    patient = patient_name.strip() or "Guest"
    appointment = db.create_appointment_booking(
        hospital=slots_info["hospital"],
        department=slots_info["department"],
        appointment_date=slots_info["date"],
        appointment_time=normalized_slot,
        patient_name=patient,
    )

    return {
        "status": "confirmed",
        "appointment": appointment,
        "message": (
            f"Appointment confirmed at {appointment['hospital']} ({appointment['department']}) "
            f"on {appointment['appointment_date']} ({appointment['appointment_time']}). "
            f"Reference: {appointment['booking_ref']}."
        ),
    }


def search_flights(
    origin: str,
    destination: str,
    date: str,
    cabin_class: str = "economy",
    preferred_time: str = "",
) -> dict[str, Any]:
    """Search available flights by origin, destination, date (next 15 days), cabin class, and time.

    Args:
        origin: Departure city or 3-letter IATA airport code (e.g., 'Delhi', 'DEL').
        destination: Arrival city or 3-letter IATA airport code (e.g., 'Mumbai', 'BOM').
        date: Departure date in YYYY-MM-DD format.
        cabin_class: Cabin class ('economy', 'premium_economy', 'business', or 'first').
        preferred_time: Optional time window ('morning', 'afternoon', 'evening') or 'HH:MM'.
    """
    normalized_date, date_err = _validate_booking_date(date, label="departure date")
    if date_err or not normalized_date:
        return {"status": "error", "message": date_err}

    return providers.search_flight_offers(
        origin=origin,
        destination=destination,
        departure_date=normalized_date,
        cabin_class=cabin_class,
        preferred_time=preferred_time,
    )


def book_flight(
    origin: str,
    destination: str,
    date: str,
    flight_number: str,
    cabin_class: str = "economy",
    passenger_name: str = "Guest",
) -> dict[str, Any]:
    """Book a seat on a specific flight for a given date (next 15 days) and cabin class.

    Args:
        origin: Departure city or IATA code.
        destination: Arrival city or IATA code.
        date: Departure date in YYYY-MM-DD format.
        flight_number: Flight number returned by `search_flights` (e.g., '6E-412').
        cabin_class: Cabin class ('economy', 'premium_economy', 'business', or 'first').
        passenger_name: Passenger full name.
    """
    normalized_date, date_err = _validate_booking_date(date, label="departure date")
    if date_err or not normalized_date:
        return {"status": "error", "message": date_err}

    search_res = providers.search_flight_offers(
        origin=origin,
        destination=destination,
        departure_date=normalized_date,
        cabin_class=cabin_class,
    )
    if search_res.get("status") != "ok":
        return search_res

    target = flight_number.strip().lower()
    matched_flight = next(
        (f for f in search_res["flights"] if f["flight_number"].lower() == target),
        None,
    )
    if matched_flight is None:
        available_nums = ", ".join(f["flight_number"] for f in search_res["flights"])
        return {
            "status": "error",
            "message": (
                f"Flight '{flight_number}' not found on {normalized_date} for "
                f"{search_res['origin']} -> {search_res['destination']}. "
                f"Available flights: {available_nums}."
            ),
        }

    if matched_flight["available_seats"] <= 0:
        return {
            "status": "unavailable",
            "message": (
                f"No {matched_flight['cabin_class']} seats remaining on flight "
                f"{matched_flight['flight_number']} on {normalized_date}."
            ),
        }

    passenger = passenger_name.strip() or "Guest"
    booking = db.create_flight_booking(
        flight_number=matched_flight["flight_number"],
        airline=matched_flight["airline"],
        origin=matched_flight["origin"],
        destination=matched_flight["destination"],
        departure_date=normalized_date,
        departure_time=matched_flight["departure_time"],
        arrival_time=matched_flight["arrival_time"],
        cabin_class=matched_flight["cabin_class"],
        passenger_name=passenger,
        price=float(matched_flight["price"]),
        currency=str(matched_flight["currency"]),
        source=str(matched_flight["source"]),
    )

    return {
        "status": "confirmed",
        "flight_booking": booking,
        "remaining_seats": matched_flight["available_seats"] - 1,
        "message": (
            f"Booked {booking['airline']} {booking['flight_number']} ({booking['cabin_class']}) "
            f"from {booking['origin']} to {booking['destination']} on {booking['departure_date']} "
            f"at {booking['departure_time']}. Reference: {booking['booking_ref']}."
        ),
    }


def list_my_bookings() -> dict[str, Any]:
    """List all saved hotel bookings, flight bookings, and hospital appointments."""
    return db.list_all_bookings()
