import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from urllib3 import disable_warnings
from urllib3.exceptions import InsecureRequestWarning


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
DB_PATH = Path(os.getenv("DB_PATH", str(BASE_DIR / "data" / "alerts.db")))
RUN_LOCK = threading.Lock()
disable_warnings(InsecureRequestWarning)

DEFAULT_SOURCES = [
    {
        "name": "Google News - Tambaram Srivilliputhur special trains",
        "url": (
            "https://news.google.com/rss/search?"
            "q=Tambaram+Srivilliputhur+special+train"
            "&hl=en-IN&gl=IN&ceid=IN:en"
        ),
    },
    {
        "name": "Google News - Tambaram Srivilliputhur special buses",
        "url": (
            "https://news.google.com/rss/search?"
            "q=Tambaram+Srivilliputhur+special+bus"
            "&hl=en-IN&gl=IN&ceid=IN:en"
        ),
    },
    {
        "name": "TNSTC / SETC",
        "url": "https://www.tnstc.in/OTRSOnline/",
    },
]

ROUTE_WORDS = (
    "tambaram",
    "srivilliputhur",
    "srivilliputtur",
    "sivilliputhur",
)
SPECIAL_WORDS = (
    "special",
    "festival",
    "pongal",
    "deepavali",
    "diwali",
    "christmas",
    "summer",
    "vacation",
    "extra",
    "additional",
)
SERVICE_WORDS = (
    "train",
    "railway",
    "rail",
    "bus",
    "tnstc",
    "setc",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def init_db() -> None:
    with connect_db() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alert_hash TEXT NOT NULL,
                source_name TEXT NOT NULL,
                source_url TEXT NOT NULL,
                service_type TEXT NOT NULL,
                number TEXT NOT NULL,
                name TEXT NOT NULL,
                departure TEXT NOT NULL,
                boarding TEXT NOT NULL,
                destination TEXT NOT NULL,
                route TEXT NOT NULL,
                availability TEXT NOT NULL,
                booking_link TEXT NOT NULL,
                announcement TEXT NOT NULL,
                created_at TEXT NOT NULL,
                notification_status TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS alerts_hash_idx
            ON alerts(alert_hash);

            CREATE TABLE IF NOT EXISTS source_status (
                source_name TEXT PRIMARY KEY,
                source_url TEXT NOT NULL,
                last_checked TEXT NOT NULL,
                status TEXT NOT NULL,
                alert_count INTEGER NOT NULL,
                error TEXT NOT NULL
            );
            """
        )


def get_sources() -> list[dict[str, str]]:
    raw_sources = os.getenv("SOURCES_JSON")
    if not raw_sources:
        return DEFAULT_SOURCES

    parsed = json.loads(raw_sources)
    if not isinstance(parsed, list):
        raise ValueError("SOURCES_JSON must be a JSON array")
    if any(not isinstance(item, dict) or "name" not in item or "url" not in item for item in parsed):
        raise ValueError("Each SOURCES_JSON item needs name and url")
    return parsed


def normalize_text(text: str) -> str:
    return " ".join(text.split())


def is_relevant(text: str) -> bool:
    lowered = text.lower()
    has_route = any(word in lowered for word in ROUTE_WORDS)
    has_special = any(word in lowered for word in SPECIAL_WORDS)
    has_service = any(word in lowered for word in SERVICE_WORDS)
    return has_route and has_special and has_service


def extract_candidates(source_url: str, html: str) -> list[tuple[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    for element in soup(["script", "style", "noscript"]):
        element.decompose()

    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()

    for anchor in soup.find_all("a"):
        text = normalize_text(anchor.get_text(" ", strip=True))
        if text and is_relevant(text):
            href = anchor.get("href")
            link = urljoin(source_url, href) if href else source_url
            key = normalize_text(text).lower()
            if key not in seen:
                candidates.append((text, link))
                seen.add(key)

    if candidates:
        return candidates

    for line in soup.get_text("\n", strip=True).splitlines():
        text = normalize_text(line)
        if text and is_relevant(text) and text.lower() not in seen:
            candidates.append((text, source_url))
            seen.add(text.lower())

    return candidates


def extract_rss_candidates(source_url: str, xml: str) -> list[tuple[str, str]]:
    root = ET.fromstring(xml)
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()

    for item in root.findall(".//item"):
        title = normalize_text(item.findtext("title", default=""))
        link = normalize_text(item.findtext("link", default="")) or source_url
        key = title.lower()
        if title and is_relevant(title) and key not in seen:
            candidates.append((title, link))
            seen.add(key)

    return candidates


def fetch_source(
    source_url: str,
    fetch_url: str | None = None,
    fetch_host: str | None = None,
) -> requests.Response:
    targets = [(fetch_url, fetch_host, False)] if fetch_url else []
    targets.append((source_url, None, True))
    last_error: requests.RequestException | None = None

    for target_url, target_host, verify in targets:
        for attempt in range(3):
            headers = {"User-Agent": "Tambaram-Srivilliputhur-Alert/1.0"}
            if target_host:
                headers["Host"] = target_host

            try:
                response = requests.get(
                    target_url,
                    headers=headers,
                    timeout=(15, 45),
                    verify=verify,
                )
                response.raise_for_status()
                return response
            except requests.RequestException as error:
                last_error = error
                if attempt < 2:
                    time.sleep(2**attempt)

    if last_error:
        raise last_error
    raise RuntimeError("Source request failed unexpectedly")


def parse_departure(text: str) -> str:
    date_match = re.search(
        r"\b(?:\d{1,2}(?:st|nd|rd|th)?\s+"
        r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|"
        r"Dec(?:ember)?)(?:\s+\d{4})?"
        r"|(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|"
        r"Dec(?:ember)?)\s+\d{1,2}(?:,\s*\d{4})?"
        r"|\d{4}-\d{2}-\d{2})\b",
        text,
        re.IGNORECASE,
    )
    time_match = re.search(
        r"\b(?:[01]?\d|2[0-3])[:.][0-5]\d(?:\s*(?:AM|PM|hrs?|hours?))?\b",
        text,
        re.IGNORECASE,
    )
    date = date_match.group(0) if date_match else ""
    time = time_match.group(0) if time_match else ""
    return " ".join(part for part in (date, time) if part) or "Not stated"


def parse_route(text: str) -> tuple[str, str, str]:
    lowered = text.lower()
    from_match = re.search(
        r"\b(?:from|leaving)\s+(tambaram|srivilliputhur|srivilliputtur|sivilliputhur)",
        text,
        re.IGNORECASE,
    )
    to_match = re.search(
        r"\b(?:to|via)\s+(tambaram|srivilliputhur|srivilliputtur|sivilliputhur)",
        text,
        re.IGNORECASE,
    )

    if from_match and to_match:
        boarding = from_match.group(1).title()
        destination = to_match.group(1).title()
    elif "tambaram" in lowered and "srivilliputhur" in lowered:
        tambaram_position = lowered.index("tambaram")
        srivilliputhur_position = min(
            position
            for word in ("srivilliputhur", "srivilliputtur", "sivilliputhur")
            if (position := lowered.find(word)) >= 0
        )
        if tambaram_position < srivilliputhur_position:
            boarding, destination = "Tambaram", "Srivilliputhur"
        else:
            boarding, destination = "Srivilliputhur", "Tambaram"
    elif "tambaram" in lowered:
        boarding, destination = "Tambaram", "Srivilliputhur"
    else:
        boarding, destination = "Srivilliputhur", "Tambaram"

    route = f"{boarding} → {destination}"
    return boarding, destination, route


def parse_alert(source_name: str, source_url: str, text: str) -> dict[str, str]:
    lowered = text.lower()
    service_type = "Train" if "train" in lowered or "railway" in lowered else "Bus"
    number_match = re.search(
        r"\b(?:train|bus|service)\s*(?:no\.?|number)?\s*[:\-]?\s*(\d{4,5})\b",
        text,
        re.IGNORECASE,
    )
    number = number_match.group(1) if number_match else "Not stated"
    boarding, destination, route = parse_route(text)

    if "sold out" in lowered or "not available" in lowered:
        availability = "Not available"
    elif "available" in lowered:
        availability = "Available"
    else:
        availability = "Check official booking link"

    booking_link = (
        "https://www.irctc.co.in/nget/train-search"
        if service_type == "Train"
        else "https://www.tnstc.in/"
    )

    return {
        "source_name": source_name,
        "source_url": source_url,
        "service_type": service_type,
        "number": number,
        "name": f"Special {service_type}",
        "departure": parse_departure(text),
        "boarding": boarding,
        "destination": destination,
        "route": route,
        "availability": availability,
        "booking_link": booking_link,
        "announcement": text,
    }


def alert_hash(source_url: str, text: str) -> str:
    value = f"{source_url}|{normalize_text(text).lower()}".encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def save_alert(alert: dict[str, str]) -> bool:
    with connect_db() as connection:
        cursor = connection.execute(
            """
            INSERT OR IGNORE INTO alerts (
                alert_hash, source_name, source_url, service_type, number, name,
                departure, boarding, destination, route, availability, booking_link,
                announcement, created_at, notification_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                alert["alert_hash"],
                alert["source_name"],
                alert["source_url"],
                alert["service_type"],
                alert["number"],
                alert["name"],
                alert["departure"],
                alert["boarding"],
                alert["destination"],
                alert["route"],
                alert["availability"],
                alert["booking_link"],
                alert["announcement"],
                utc_now(),
                "Pending",
            ),
        )
        return cursor.rowcount == 1


def format_telegram(alert: dict[str, str]) -> str:
    return (
        f"New {alert['service_type']} alert\n"
        f"Number: {alert['number']}\n"
        f"Name: {alert['name']}\n"
        f"Departure: {alert['departure']}\n"
        f"Boarding: {alert['boarding']}\n"
        f"Destination: {alert['destination']}\n"
        f"Route: {alert['route']}\n"
        f"Availability: {alert['availability']}\n"
        f"Booking: {alert['booking_link']}\n"
        f"Source: {alert['source_url']}\n"
        f"Announcement: {alert['announcement']}"
    )


def send_telegram(alert: dict[str, str]) -> str:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_ids = os.getenv("TELEGRAM_CHAT_ID", "")

    if not token or not chat_ids:
        return "Not configured"

    endpoint = f"https://api.telegram.org/bot{token}/sendMessage"
    message = format_telegram(alert)
    errors: list[str] = []

    for chat_id in (item.strip() for item in chat_ids.split(",")):
        if not chat_id:
            continue

        try:
            response = requests.post(
                endpoint,
                json={
                    "chat_id": chat_id,
                    "text": message,
                    "disable_web_page_preview": False,
                },
                timeout=15,
            )
            response.raise_for_status()
        except requests.RequestException as error:
            errors.append(f"{chat_id}: {error}")

    return "; ".join(errors) if errors else "Sent"


def update_notification_status(alert_hash_value: str, status: str) -> None:
    with connect_db() as connection:
        connection.execute(
            "UPDATE alerts SET notification_status = ? WHERE alert_hash = ?",
            (status, alert_hash_value),
        )


def update_source_status(
    source_name: str,
    source_url: str,
    status: str,
    alert_count: int,
    error: str,
) -> None:
    with connect_db() as connection:
        connection.execute(
            """
            INSERT INTO source_status (
                source_name, source_url, last_checked, status, alert_count, error
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_name) DO UPDATE SET
                source_url = excluded.source_url,
                last_checked = excluded.last_checked,
                status = excluded.status,
                alert_count = excluded.alert_count,
                error = excluded.error
            """,
            (source_name, source_url, utc_now(), status, alert_count, error),
        )


def run_monitor() -> dict[str, object]:
    if not RUN_LOCK.acquire(blocking=False):
        return {"status": "already_running", "new_alerts": 0}

    init_db()
    new_alerts = 0
    source_results: list[dict[str, object]] = []

    try:
        for source in get_sources():
            source_name = source["name"]
            source_url = source["url"]
            alert_count = 0

            try:
                response = fetch_source(
                    source_url,
                    source.get("fetch_url"),
                    source.get("fetch_host"),
                )
                if "news.google.com/rss/" in source_url:
                    candidates = extract_rss_candidates(source_url, response.text)
                else:
                    candidates = extract_candidates(source_url, response.text)

                for text, candidate_url in candidates:
                    alert = parse_alert(source_name, candidate_url, text)
                    alert["alert_hash"] = alert_hash(candidate_url, text)
                    if save_alert(alert):
                        new_alerts += 1
                        alert_count += 1
                        notification_status = send_telegram(alert)
                        update_notification_status(alert["alert_hash"], notification_status)

                update_source_status(source_name, source_url, "ok", alert_count, "")
                source_results.append(
                    {
                        "name": source_name,
                        "status": "ok",
                        "new_alerts": alert_count,
                    }
                )
            except requests.RequestException as error:
                message = str(error)
                update_source_status(source_name, source_url, "error", 0, message)
                source_results.append(
                    {
                        "name": source_name,
                        "status": "error",
                        "error": message,
                    }
                )
            except (ValueError, json.JSONDecodeError, ET.ParseError) as error:
                message = str(error)
                update_source_status(source_name, source_url, "error", 0, message)
                source_results.append(
                    {
                        "name": source_name,
                        "status": "error",
                        "error": message,
                    }
                )

        return {
            "status": "completed",
            "new_alerts": new_alerts,
            "sources": source_results,
        }
    finally:
        RUN_LOCK.release()


def get_alerts(limit: int = 100) -> list[dict[str, object]]:
    init_db()
    with connect_db() as connection:
        rows = connection.execute(
            """
            SELECT id, source_name, source_url, service_type, number, name,
                   departure, boarding, destination, route, availability,
                   booking_link, announcement, created_at, notification_status
            FROM alerts
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_status() -> dict[str, object]:
    init_db()
    active_source_names = {source["name"] for source in get_sources()}
    with connect_db() as connection:
        rows = connection.execute(
            """
            SELECT source_name, source_url, last_checked, status, alert_count, error
            FROM source_status
            ORDER BY source_name
            """
        ).fetchall()
        alert_count = connection.execute(
            "SELECT COUNT(*) AS count FROM alerts"
        ).fetchone()["count"]

    return {
        "alert_count": alert_count,
        "sources": [
            dict(row) for row in rows if row["source_name"] in active_source_names
        ],
    }
