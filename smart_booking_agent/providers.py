"""External free data providers (Open-Meteo, OpenStreetMap Overpass, optional Duffel Test Mode)."""

from __future__ import annotations

import hashlib
import os
from typing import Any

import httpx

from . import db

AIRPORT_CODES: dict[str, tuple[str, str]] = {
    "delhi": ("DEL", "New Delhi"),
    "new delhi": ("DEL", "New Delhi"),
    "mumbai": ("BOM", "Mumbai"),
    "bengaluru": ("BLR", "Bengaluru"),
    "bangalore": ("BLR", "Bengaluru"),
    "chandigarh": ("IXC", "Chandigarh"),
    "shimla": ("SLV", "Shimla"),
    "pune": ("PNQ", "Pune"),
    "hyderabad": ("HYD", "Hyderabad"),
    "chennai": ("MAA", "Chennai"),
    "kolkata": ("CCU", "Kolkata"),
    "goa": ("GOI", "Goa"),
    "jaipur": ("JAI", "Jaipur"),
    "london": ("LHR", "London"),
    "dubai": ("DXB", "Dubai"),
    "new york": ("JFK", "New York"),
    "singapore": ("SIN", "Singapore"),
    "zurich": ("ZRH", "Zurich"),
    "tokyo": ("HND", "Tokyo"),
    "paris": ("CDG", "Paris"),
}

_MOCK_COORDS: dict[str, tuple[float, float, str]] = {
    "shimla": (31.1048, 77.1734, "Shimla, India"),
    "manali": (32.2432, 77.1892, "Manali, India"),
    "leh": (34.1526, 77.5771, "Leh, India"),
    "zurich": (47.3769, 8.5417, "Zurich, Switzerland"),
    "london": (51.5074, -0.1278, "London, United Kingdom"),
    "tokyo": (35.6762, 139.6503, "Tokyo, Japan"),
    "delhi": (28.6139, 77.2090, "New Delhi, India"),
    "mumbai": (19.0760, 72.8777, "Mumbai, India"),
    "bengaluru": (12.9716, 77.5946, "Bengaluru, India"),
    "bangalore": (12.9716, 77.5946, "Bengaluru, India"),
    "pune": (18.5204, 73.8567, "Pune, India"),
}

_SAMPLE_FLIGHT_TEMPLATES: list[dict[str, Any]] = [
    {
        "airline": "IndiGo",
        "code": "6E",
        "dep_time": "06:30",
        "arr_time": "08:45",
        "window": "morning",
        "base_economy_usd": 72,
    },
    {
        "airline": "Air India",
        "code": "AI",
        "dep_time": "09:45",
        "arr_time": "12:05",
        "window": "morning",
        "base_economy_usd": 88,
    },
    {
        "airline": "Akasa Air",
        "code": "QP",
        "dep_time": "14:15",
        "arr_time": "16:30",
        "window": "afternoon",
        "base_economy_usd": 79,
    },
    {
        "airline": "Air India Express",
        "code": "IX",
        "dep_time": "19:20",
        "arr_time": "21:40",
        "window": "evening",
        "base_economy_usd": 94,
    },
]

_CABIN_MULTIPLIER: dict[str, float] = {
    "economy": 1.0,
    "premium_economy": 1.55,
    "business": 2.8,
    "first": 4.4,
}


def is_mock_mode() -> bool:
    """Return True if offline mock data mode is enabled via env."""
    return (
        os.getenv("USE_MOCK_DATA", "").strip().lower() == "true"
        or os.getenv("USE_MOCK_WEATHER", "").strip().lower() == "true"
    )


def resolve_airport(location: str) -> tuple[str, str]:
    """Resolve a city name or 3-letter IATA code into (IATA_CODE, display_name)."""
    cleaned = location.strip()
    if not cleaned:
        return ("", "")
    lowered = cleaned.lower()
    if lowered in AIRPORT_CODES:
        return AIRPORT_CODES[lowered]
    if len(cleaned) == 3 and cleaned.isalpha():
        code = cleaned.upper()
        for _, (iata, label) in AIRPORT_CODES.items():
            if iata == code:
                return (code, label)
        return (code, code)
    # Derive a clean 3-letter code for other city names
    letters = "".join(ch for ch in cleaned.upper() if ch.isalpha())
    derived = (letters[:3] or "CTY").ljust(3, "X")
    return (derived, cleaned.title())


def geocode_city(city: str) -> dict[str, Any]:
    """Resolve city name to coordinates and display label via Open-Meteo Geocoding."""
    city_clean = city.strip()
    if not city_clean:
        return {"status": "error", "message": "City name cannot be empty."}

    short_city = city_clean.split(",")[0].strip()

    if is_mock_mode():
        coords = _MOCK_COORDS.get(
            city_clean.lower(),
            _MOCK_COORDS.get(short_city.lower(), (28.6139, 77.2090, short_city.title())),
        )
        return {
            "status": "ok",
            "city": coords[2],
            "city_key": short_city.lower(),
            "latitude": coords[0],
            "longitude": coords[1],
            "source": "mock",
        }

    candidates = [city_clean]
    if short_city and short_city.lower() != city_clean.lower():
        candidates.append(short_city)

    try:
        with httpx.Client(timeout=10.0) as client:
            for query_name in candidates:
                resp = client.get(
                    "https://geocoding-api.open-meteo.com/v1/search",
                    params={"name": query_name, "count": 1, "language": "en", "format": "json"},
                )
                resp.raise_for_status()
                results = resp.json().get("results") or []
                if results:
                    place = results[0]
                    resolved = f"{place.get('name', query_name)}, {place.get('country', '')}".strip(", ")
                    return {
                        "status": "ok",
                        "city": resolved,
                        "city_key": str(place.get("name", short_city)).lower(),
                        "latitude": float(place["latitude"]),
                        "longitude": float(place["longitude"]),
                        "source": "open-meteo",
                    }
            return {
                "status": "error",
                "message": f"Could not find geographic coordinates for '{city_clean}'.",
            }
    except httpx.HTTPError as exc:
        return {"status": "error", "message": f"Geocoding request failed: {exc}"}


def _format_osm_address(tags: dict[str, Any], fallback_city: str) -> str:
    parts = [
        tags.get("addr:housenumber"),
        tags.get("addr:street"),
        tags.get("addr:suburb") or tags.get("addr:district"),
        tags.get("addr:city") or fallback_city,
    ]
    cleaned = [str(p).strip() for p in parts if p]
    return ", ".join(cleaned) if cleaned else fallback_city


def _fallback_places(city_display: str, category: str) -> list[dict[str, Any]]:
    short_city = city_display.split(",")[0].strip() or "City"
    if category == "hotel":
        return [
            {
                "name": f"{short_city} Grand Regency",
                "address": f"Central Avenue, {short_city}",
                "latitude": None,
                "longitude": None,
                "source": "fallback",
            },
            {
                "name": f"{short_city} Heritage Inn",
                "address": f"Mall Road, {short_city}",
                "latitude": None,
                "longitude": None,
                "source": "fallback",
            },
            {
                "name": f"{short_city} Alpine Suites",
                "address": f"Hillside Enclave, {short_city}",
                "latitude": None,
                "longitude": None,
                "source": "fallback",
            },
        ]
    return [
        {
            "name": f"{short_city} General Hospital",
            "address": f"Medical District, {short_city}",
            "latitude": None,
            "longitude": None,
            "source": "fallback",
        },
        {
            "name": f"Apollo Care {short_city}",
            "address": f"Health Square, {short_city}",
            "latitude": None,
            "longitude": None,
            "source": "fallback",
        },
        {
            "name": f"Metro Heart & Health {short_city}",
            "address": f"Station Road, {short_city}",
            "latitude": None,
            "longitude": None,
            "source": "fallback",
        },
    ]


def _query_nominatim_places(
    query: str,
    category: str,
    fallback_city: str,
) -> list[dict[str, Any]]:
    """Query OpenStreetMap Nominatim for real hotels or hospitals."""
    places: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": query, "format": "jsonv2", "limit": 12},
                headers={"User-Agent": "BookingConcierge/1.0 (local-dev)"},
            )
            if resp.status_code != 200:
                return []
            payload = resp.json()
            if not isinstance(payload, list):
                return []

        for item in payload:
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            if category == "hospital" and "blood bank" in name.lower():
                continue
            key = name.lower()
            if key in seen_names:
                continue
            seen_names.add(key)

            display = str(item.get("display_name") or "").strip()
            # Keep a concise address without repeating the name
            addr_parts = [p.strip() for p in display.split(",")[1:4] if p.strip()]
            places.append(
                {
                    "name": name,
                    "address": ", ".join(addr_parts) or fallback_city,
                    "latitude": float(item["lat"]) if item.get("lat") else None,
                    "longitude": float(item["lon"]) if item.get("lon") else None,
                    "source": "openstreetmap",
                }
            )
            if len(places) >= 8:
                break
    except (httpx.HTTPError, ValueError, TypeError):
        return []
    return places


def search_specific_place(query: str, city: str, category: str) -> dict[str, Any] | None:
    """Look up a specific named hospital or hotel via Nominatim and cache it if found."""
    if is_mock_mode():
        return None
    short_city = city.split(",")[0].strip() if city else ""
    full_query = f"{query.strip()} {short_city}".strip()
    matches = _query_nominatim_places(full_query, category=category, fallback_city=short_city or "City")
    if not matches:
        return None
    best = matches[0]
    if short_city:
        db.add_cached_place(short_city.lower(), category, best)
    return best


def fetch_real_places(city: str, category: str) -> dict[str, Any]:
    """Fetch real hotels ('hotel') or hospitals ('hospital') via OpenStreetMap + cache."""
    geo = geocode_city(city)
    if geo.get("status") != "ok":
        return geo

    city_key = geo["city_key"]
    city_display = geo["city"]
    short_city = city_display.split(",")[0].strip()

    cached = db.get_cached_places(city_key, category)
    if cached:
        return {
            "status": "ok",
            "city": city_display,
            "city_key": city_key,
            "places": cached,
            "source": cached[0].get("source", "openstreetmap"),
            "cached": True,
        }

    if is_mock_mode():
        places = _fallback_places(city_display, category)
        for item in places:
            item["source"] = "mock"
        db.save_cached_places(city_key, category, places)
        return {
            "status": "ok",
            "city": city_display,
            "city_key": city_key,
            "places": places,
            "source": "mock",
            "cached": False,
        }

    # 1. Try OpenStreetMap Nominatim search first
    search_term = f"{'hotel' if category == 'hotel' else 'hospital'} {short_city}"
    places = _query_nominatim_places(search_term, category=category, fallback_city=short_city)
    source = "openstreetmap"

    # 2. Fallback to Overpass API if Nominatim returned empty
    if not places:
        osm_filter = '["tourism"="hotel"]' if category == "hotel" else '["amenity"="hospital"]'
        lat = geo["latitude"]
        lon = geo["longitude"]
        overpass_query = (
            f"[out:json][timeout:12];"
            f"("
            f'node{osm_filter}["name"](around:9000,{lat},{lon});'
            f'way{osm_filter}["name"](around:9000,{lat},{lon});'
            f");"
            f"out center 15;"
        )
        try:
            with httpx.Client(timeout=14.0) as client:
                resp = client.post(
                    "https://overpass-api.de/api/interpreter",
                    data={"data": overpass_query},
                    headers={"User-Agent": "SmartBookingAgent/1.0"},
                )
                resp.raise_for_status()
                elements = resp.json().get("elements") or []

            seen_names: set[str] = set()
            for el in elements:
                tags = el.get("tags") or {}
                name = str(tags.get("name") or "").strip()
                if not name:
                    continue
                key = name.lower()
                if key in seen_names:
                    continue
                seen_names.add(key)

                center = el.get("center") or {}
                places.append(
                    {
                        "name": name,
                        "address": _format_osm_address(tags, short_city),
                        "latitude": el.get("lat") or center.get("lat"),
                        "longitude": el.get("lon") or center.get("lon"),
                        "source": "openstreetmap",
                    }
                )
                if len(places) >= 8:
                    break
        except (httpx.HTTPError, ValueError):
            places = []

    if places:
        db.save_cached_places(city_key, category, places)
    else:
        places = _fallback_places(city_display, category)
        source = "fallback"

    return {
        "status": "ok",
        "city": city_display,
        "city_key": city_key,
        "places": places,
        "source": source,
        "cached": False,
    }


def _matches_time_preference(dep_time: str, window: str, preferred_time: str) -> bool:
    pref = preferred_time.strip().lower()
    if not pref:
        return True
    if pref in {"morning", "afternoon", "evening"}:
        return window == pref
    if ":" in pref:
        return dep_time.startswith(pref[:2].zfill(2))
    return True


def _build_hybrid_flights(
    origin_code: str,
    dest_code: str,
    departure_date: str,
    cabin_class: str,
) -> list[dict[str, Any]]:
    """Build deterministic realistic flight schedules for any route and date."""
    seed_bytes = hashlib.sha256(f"{origin_code}-{dest_code}".encode()).digest()
    multiplier = _CABIN_MULTIPLIER[cabin_class]
    capacity = db.CABIN_CLASS_CAPACITY[cabin_class]

    flights: list[dict[str, Any]] = []
    for idx, tpl in enumerate(_SAMPLE_FLIGHT_TEMPLATES):
        num = 100 + ((seed_bytes[idx] * 7 + idx * 31) % 850)
        flight_no = f"{tpl['code']}-{num}"
        booked = db.get_booked_flight_seats(flight_no, departure_date, cabin_class)
        remaining = max(0, capacity - booked)
        price = round(tpl["base_economy_usd"] * multiplier, 2)
        flights.append(
            {
                "flight_number": flight_no,
                "airline": tpl["airline"],
                "origin": origin_code,
                "destination": dest_code,
                "departure_date": departure_date,
                "departure_time": tpl["dep_time"],
                "arrival_time": tpl["arr_time"],
                "time_window": tpl["window"],
                "cabin_class": cabin_class,
                "available_seats": remaining,
                "price": price,
                "currency": "USD",
                "source": "hybrid_schedule",
            }
        )
    return flights


def search_flight_offers(
    origin: str,
    destination: str,
    departure_date: str,
    cabin_class: str = "economy",
    preferred_time: str = "",
) -> dict[str, Any]:
    """Search flights via Duffel Test Mode (if DUFFEL_API_TOKEN is set) or hybrid schedules."""
    origin_code, origin_name = resolve_airport(origin)
    dest_code, dest_name = resolve_airport(destination)

    if not origin_code or not dest_code:
        return {"status": "error", "message": "Origin and destination are required."}
    if origin_code == dest_code:
        return {"status": "error", "message": "Origin and destination must be different."}

    normalized_cabin = cabin_class.strip().lower().replace(" ", "_")
    if normalized_cabin not in db.CABIN_CLASS_CAPACITY:
        return {
            "status": "error",
            "message": (
                f"Unsupported cabin class '{cabin_class}'. "
                f"Choose from: {', '.join(db.CABIN_CLASS_CAPACITY)}."
            ),
        }

    duffel_token = os.getenv("DUFFEL_API_TOKEN", "").strip()
    if duffel_token and not is_mock_mode():
        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    "https://api.duffel.com/air/offer_requests?return_offers=true",
                    headers={
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                        "Duffel-Version": "v2",
                        "Authorization": f"Bearer {duffel_token}",
                    },
                    json={
                        "data": {
                            "cabin_class": normalized_cabin,
                            "slices": [
                                {
                                    "origin": origin_code,
                                    "destination": dest_code,
                                    "departure_date": departure_date,
                                }
                            ],
                            "passengers": [{"type": "adult"}],
                        }
                    },
                )
                if resp.status_code == 201:
                    raw_offers = resp.json().get("data", {}).get("offers", [])[:6]
                    mapped: list[dict[str, Any]] = []
                    for offer in raw_offers:
                        seg = offer["slices"][0]["segments"][0]
                        dep_iso = seg["departing_at"]
                        arr_iso = seg["arriving_at"]
                        dep_hm = dep_iso[11:16]
                        arr_hm = arr_iso[11:16]
                        hour = int(dep_hm[:2])
                        window = "morning" if hour < 12 else ("afternoon" if hour < 17 else "evening")
                        carrier = seg.get("marketing_carrier", {})
                        flight_no = f"{carrier.get('iata_code', 'DF')}-{seg.get('marketing_carrier_flight_number', '101')}"
                        booked = db.get_booked_flight_seats(flight_no, departure_date, normalized_cabin)
                        remaining = max(0, db.CABIN_CLASS_CAPACITY[normalized_cabin] - booked)
                        if _matches_time_preference(dep_hm, window, preferred_time):
                            mapped.append(
                                {
                                    "offer_id": offer["id"],
                                    "flight_number": flight_no,
                                    "airline": offer.get("owner", {}).get("name", "Duffel Air"),
                                    "origin": origin_code,
                                    "destination": dest_code,
                                    "departure_date": departure_date,
                                    "departure_time": dep_hm,
                                    "arrival_time": arr_hm,
                                    "time_window": window,
                                    "cabin_class": normalized_cabin,
                                    "available_seats": remaining,
                                    "price": float(offer["total_amount"]),
                                    "currency": offer["total_currency"],
                                    "source": "duffel_test",
                                }
                            )
                    if mapped:
                        return {
                            "status": "ok",
                            "origin": f"{origin_name} ({origin_code})",
                            "destination": f"{dest_name} ({dest_code})",
                            "departure_date": departure_date,
                            "cabin_class": normalized_cabin,
                            "flights": mapped,
                            "source": "duffel_test",
                        }
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            pass

    all_flights = _build_hybrid_flights(origin_code, dest_code, departure_date, normalized_cabin)
    filtered = [
        f
        for f in all_flights
        if _matches_time_preference(f["departure_time"], f["time_window"], preferred_time)
    ]
    return {
        "status": "ok",
        "origin": f"{origin_name} ({origin_code})",
        "destination": f"{dest_name} ({dest_code})",
        "departure_date": departure_date,
        "cabin_class": normalized_cabin,
        "flights": filtered if filtered else all_flights,
        "filtered_exact": bool(filtered) or not preferred_time.strip(),
        "source": "hybrid_schedule",
    }

