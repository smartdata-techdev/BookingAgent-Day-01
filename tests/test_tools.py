"""Unit tests for Smart Booking Agent tools, rules, and ADK agent loading."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from smart_booking_agent import root_agent
from smart_booking_agent.tools import (
    book_appointment,
    book_flight,
    book_hotel,
    check_appointment_slots,
    get_weather_forecast,
    list_hospitals_and_departments,
    list_my_bookings,
    search_available_hotels,
    search_flights,
    search_hospitals,
)


def _future_iso(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """Use an isolated temporary SQLite DB and mock weather by default in tests."""
    db_file = tmp_path / "test_bookings.db"
    monkeypatch.setenv("BOOKING_DB_PATH", str(db_file))
    monkeypatch.setenv("USE_MOCK_WEATHER", "true")


def test_adk_root_agent_loads_with_all_tools():
    assert root_agent.name == "smart_booking_agent"
    assert len(root_agent.tools) == 6


def test_hotel_booking_succeeds_when_temp_below_15_with_from_to_dates():
    from_d = _future_iso(2)
    to_d = _future_iso(5)
    result = book_hotel(
        city="Shimla",
        check_in_date=from_d,
        check_out_date=to_d,
        guest_name="Aarav",
    )
    assert result["status"] == "confirmed"
    assert result["booking"]["booking_ref"] == "HTL-0001"
    assert result["booking"]["nights"] == 3
    assert result["booking"]["check_out_date"] == to_d
    assert result["booking"]["temperature_c"] < 15.0

    saved = list_my_bookings()
    assert len(saved["hotel_bookings"]) == 1
    assert saved["hotel_bookings"][0]["guest_name"] == "Aarav"


def test_hotel_booking_rejected_when_temp_15_or_above():
    result = book_hotel(
        city="Mumbai",
        check_in_date=_future_iso(2),
        check_out_date=_future_iso(3),
        guest_name="Aarav",
    )
    assert result["status"] == "rejected"
    assert result["temperature_c"] >= 15.0

    saved = list_my_bookings()
    assert saved["hotel_bookings"] == []


def test_15_day_booking_window_enforced():
    too_far = _future_iso(20)
    hotel_err = book_hotel(city="Shimla", check_in_date=too_far)
    assert hotel_err["status"] == "error"
    assert "15 days" in hotel_err["message"]

    appt_err = check_appointment_slots(
        hospital="Apollo Care Hospital",
        department="Cardiology",
        date=too_far,
    )
    assert appt_err["status"] == "error"
    assert "15 days" in appt_err["message"]

    flight_err = search_flights(origin="DEL", destination="BOM", date=too_far)
    assert flight_err["status"] == "error"
    assert "15 days" in flight_err["message"]

    # Check-out must be after check-in
    invalid_range = book_hotel(
        city="Shimla",
        check_in_date=_future_iso(4),
        check_out_date=_future_iso(3),
    )
    assert invalid_range["status"] == "error"


def test_open_meteo_weather_parsing_boundary_15c(monkeypatch):
    """Verify real Open-Meteo parsing and strict < 15.0°C boundary (15.0°C rejected)."""
    monkeypatch.setenv("USE_MOCK_WEATHER", "false")
    target_date = _future_iso(3)

    class FakeResponse:
        def __init__(self, payload: dict, status_code: int = 200):
            self._payload = payload
            self.status_code = status_code

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise RuntimeError("HTTP error")

        def json(self) -> dict:
            return self._payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get(self, url: str, params: dict | None = None):
            if "geocoding-api.open-meteo.com" in url:
                return FakeResponse(
                    {
                        "results": [
                            {
                                "name": "Testville",
                                "country": "India",
                                "latitude": 31.1,
                                "longitude": 77.1,
                            }
                        ]
                    }
                )
            return FakeResponse(
                {
                    "daily": {
                        "temperature_2m_min": [10.0],
                        "temperature_2m_max": [20.0],
                    }
                }
            )

    monkeypatch.setattr("smart_booking_agent.tools.httpx.Client", FakeClient)

    weather = get_weather_forecast(city="Testville", date=target_date)
    assert weather["status"] == "ok"
    assert weather["temperature_c"] == 15.0
    assert weather["eligible_for_hotel"] is False

    booking = book_hotel(city="Testville", check_in_date=target_date)
    assert booking["status"] == "rejected"


def test_invalid_inputs_return_clear_errors():
    bad_date = get_weather_forecast(city="Shimla", date="15-12-2026")
    assert bad_date["status"] == "error"

    bad_nights = book_hotel(city="Shimla", check_in_date=_future_iso(2), nights=0)
    assert bad_nights["status"] == "error"


def test_hospital_appointment_1_hour_slots_and_double_booking_guard():
    catalog = list_hospitals_and_departments()
    assert "Apollo Care Hospital" in catalog["hospitals"]
    assert "09:00 - 10:00" in catalog["daily_time_slots"]

    target_date = _future_iso(4)
    slots_before = check_appointment_slots(
        hospital="apollo",
        department="cardiology",
        date=target_date,
    )
    assert slots_before["status"] == "ok"
    assert "09:00 - 10:00" in slots_before["available_slots"]

    # Supports both '9:00' shorthand and full '09:00 - 10:00' range
    first = book_appointment(
        hospital="apollo",
        department="cardiology",
        date=target_date,
        time="9:00",
        patient_name="Meera",
    )
    assert first["status"] == "confirmed"
    assert first["appointment"]["booking_ref"] == "APT-0001"
    assert first["appointment"]["appointment_time"] == "09:00 - 10:00"

    duplicate = book_appointment(
        hospital="Apollo Care Hospital",
        department="Cardiology",
        date=target_date,
        time="09:00 - 10:00",
        patient_name="Rohan",
    )
    assert duplicate["status"] == "unavailable"
    assert "09:00 - 10:00" not in duplicate["available_slots"]


def test_search_available_hotels_and_room_class_inventory():
    from_d = _future_iso(5)
    to_d = _future_iso(7)
    search = search_available_hotels(city="Shimla", check_in_date=from_d, check_out_date=to_d)
    assert search["status"] == "ok"
    assert search["nights"] == 2
    assert search["eligible_for_hotel"] is True
    first_hotel = search["hotels"][0]["hotel_name"]
    assert search["hotels"][0]["rooms"]["Suite"]["available_rooms"] == 2

    b1 = book_hotel(
        city="Shimla",
        check_in_date=from_d,
        check_out_date=to_d,
        hotel_name=first_hotel,
        room_class="Suite",
        guest_name="Guest 1",
    )
    b2 = book_hotel(
        city="Shimla",
        check_in_date=from_d,
        check_out_date=to_d,
        hotel_name=first_hotel,
        room_class="Suite",
        guest_name="Guest 2",
    )
    b3 = book_hotel(
        city="Shimla",
        check_in_date=from_d,
        check_out_date=to_d,
        hotel_name=first_hotel,
        room_class="Suite",
        guest_name="Guest 3",
    )
    assert b1["status"] == "confirmed"
    assert b2["status"] == "confirmed"
    assert b3["status"] == "unavailable"


def test_nominatim_places_fetch_with_city_typo_fallback(monkeypatch):
    monkeypatch.setenv("USE_MOCK_WEATHER", "false")
    monkeypatch.setenv("USE_MOCK_DATA", "false")

    class FakeResp:
        def __init__(self, payload, status_code: int = 200):
            self._payload = payload
            self.status_code = status_code

        def raise_for_status(self) -> None:
            return None

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get(self, url: str, params: dict | None = None, headers: dict | None = None):
            if "geocoding-api.open-meteo.com" in url:
                # Simulate typo 'Mohali, panjab' failing first, then 'Mohali' succeeding
                if params and params.get("name") == "Mohali, panjab":
                    return FakeResp({"results": None})
                return FakeResp(
                    {
                        "results": [
                            {"name": "Mohali", "country": "India", "latitude": 30.68, "longitude": 76.72}
                        ]
                    }
                )
            if "nominatim.openstreetmap.org" in url:
                return FakeResp(
                    [
                        {
                            "name": "Sohana Hospital",
                            "display_name": "Sohana Hospital, Sector 77, Mohali, Punjab, India",
                            "lat": "30.67",
                            "lon": "76.70",
                        }
                    ]
                )
            return FakeResp({})

    monkeypatch.setattr("smart_booking_agent.providers.httpx.Client", FakeClient)

    res = search_hospitals(city="Mohali, panjab")
    assert res["status"] == "ok"
    assert res["source"] == "openstreetmap"
    assert res["hospitals"][0]["name"] == "Sohana Hospital"

    appt = book_appointment(
        hospital="Sohana",
        department="Cardiology",
        date=_future_iso(6),
        time="14:00 - 15:00",
        patient_name="Kiran",
        city="Mohali",
    )
    assert appt["status"] == "confirmed"
    assert appt["appointment"]["hospital"] == "Sohana Hospital"


def test_flight_search_and_booking_seat_inventory():
    dep_date = _future_iso(7)
    search = search_flights(
        origin="Delhi",
        destination="Mumbai",
        date=dep_date,
        cabin_class="first",
        preferred_time="morning",
    )
    assert search["status"] == "ok"
    assert len(search["flights"]) >= 1
    chosen = search["flights"][0]
    assert chosen["cabin_class"] == "first"
    assert chosen["available_seats"] == 2

    f1 = book_flight(
        origin="DEL",
        destination="BOM",
        date=dep_date,
        flight_number=chosen["flight_number"],
        cabin_class="first",
        passenger_name="P1",
    )
    f2 = book_flight(
        origin="DEL",
        destination="BOM",
        date=dep_date,
        flight_number=chosen["flight_number"],
        cabin_class="first",
        passenger_name="P2",
    )
    f3 = book_flight(
        origin="DEL",
        destination="BOM",
        date=dep_date,
        flight_number=chosen["flight_number"],
        cabin_class="first",
        passenger_name="P3",
    )
    assert f1["status"] == "confirmed"
    assert f1["flight_booking"]["booking_ref"] == "FLT-0001"
    assert f2["status"] == "confirmed"
    assert f3["status"] == "unavailable"

    all_saved = list_my_bookings()
    assert len(all_saved["flight_bookings"]) == 2
