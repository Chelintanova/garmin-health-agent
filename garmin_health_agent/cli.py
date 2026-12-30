"""Collect Garmin observations and export local summaries."""

import argparse
import csv
import io
import json
import logging
import os
import sqlite3
import sys
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from garmin_personal_api import GarminPersonalApiClient
from garmin_personal_api.errors import HttpError

from garmin_health_agent.core import (
    METRICS,
    MSK,
    ROOT,
    Record,
    client_factory,
    collect,
    metrics,
)

HOURS = (12, 20)
SCHEMA = """
CREATE TABLE IF NOT EXISTS state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    start_day TEXT
);
CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY,
    day TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS observations_day ON observations(day, id);
CREATE TABLE IF NOT EXISTS runs (
    slot TEXT PRIMARY KEY,
    observation_id INTEGER NOT NULL REFERENCES observations(id),
    summary TEXT NOT NULL
);
"""


def due_slots(start: date, now: datetime) -> Iterator[datetime]:
    """Yield elapsed Moscow collection slots in chronological order."""
    day = start
    while day <= now.date():
        for hour in HOURS:
            slot = datetime.combine(day, time(hour), MSK)
            if slot <= now:
                yield slot
        day += timedelta(days=1)


def summary(slot: datetime, observed: str, payload: Record) -> str:
    """Render the legacy Markdown report for a saved observation."""
    day = slot.date().isoformat()
    values = metrics(payload, day)
    lines = [
        "# Сводка Garmin",
        "",
        f"- Слот по Москве — {day} {slot:%H:%M}",
        f"- Данные получены — {observed} (московское время)",
    ]
    for key, (label, unit) in METRICS.items():
        display = f"{values[key]} {unit}" if key in values else "нет данных"
        lines.append(f"- {label} — {display}")
    for key, label in (
        ("sleep", "Сон"),
        ("hrv", "Вариабельность пульса"),
        ("spo2", "SpO₂"),
        ("cycle_summary", "Сводка цикла"),
        ("cycle_day", "Данные дня цикла"),
    ):
        status = payload[key]["status"]
        display = {
            "ok": "получено и сохранено локально",
            "empty": "нет данных",
        }.get(status, status)
        lines.append(f"- {label} — {display}")
    return "\n".join(lines) + "\n"


def save_text(path: Path, content: str) -> None:
    """Replace an exported file after writing it in the same directory."""
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
    ) as temporary:
        temp_path = Path(temporary.name)
        try:
            temporary.write(content)
        except BaseException:
            temporary.close()
            temp_path.unlink(missing_ok=True)
            raise
    try:
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def export_trends(db: sqlite3.Connection, directory: Path) -> None:
    """Export the latest observation per day to CSV and SVG."""
    rows = [
        (day, metrics(json.loads(payload), day))
        for day, payload in db.execute("""
            SELECT day, payload FROM observations
            WHERE id IN (SELECT MAX(id) FROM observations GROUP BY day)
            ORDER BY day
        """)
    ]
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("date", *METRICS))
    for day, values in rows:
        writer.writerow((day, *(values.get(key) for key in METRICS)))
    save_text(directory / "trends.csv", output.getvalue())

    rows = rows[-30:]
    svg = [
        (
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'width="800" height="500" '
            'viewBox="0 0 800 500" font-family="sans-serif">'
        ),
        '<rect width="800" height="500" fill="white"/>',
    ]
    for index, (key, (label, unit)) in enumerate(METRICS.items()):
        top = 25 + index * 155
        points = [
            (
                i,
                values[key],
            )
            for i, (_, values) in enumerate(rows)
            if key in values
        ]
        svg.append(
            f'<text x="25" y="{top}" font-size="16">{label}, {unit}</text>'
        )
        if not points:
            svg.append(f'<text x="25" y="{top + 32}">Нет данных</text>')
            continue
        low, high = min(v for _, v in points), max(v for _, v in points)
        svg.append(
            f'<text x="25" y="{top + 24}" font-size="12">'
            f"{low:g} — {high:g}</text>"
        )
        previous = None
        for i, value in points:
            x = 90 + 650 * i / max(1, len(rows) - 1)
            y = top + 112 - 70 * (value - low) / (high - low or 1)
            if previous and i == previous[0] + 1:
                _, px, py = previous
                svg.append(
                    f'<path d="M {px} {py} L {x} {y}" stroke="#126d80"/>'
                )
            svg.append(
                f'<circle cx="{x}" cy="{y}" r="3" fill="#126d80"><title>'
                f"{rows[i][0]} — {value:g}</title></circle>"
            )
            previous = (i, x, y)
        svg.append(
            f'<text x="90" y="{top + 135}" font-size="12">{rows[0][0]}</text>'
        )
        if len(rows) > 1:
            svg.append(
                f'<text x="740" y="{top + 135}" font-size="12" '
                f'text-anchor="end">{rows[-1][0]}</text>'
            )
    save_text(directory / "trends.svg", "\n".join([*svg, "</svg>"]))


def run(
    db: sqlite3.Connection,
    directory: Path,
    now: datetime,
    start: date,
    client_factory: Callable[
        [],
        AbstractContextManager[GarminPersonalApiClient],
    ],
) -> int:
    """Collect pending slots and return the total of completed slots."""
    db.executescript(SCHEMA)
    db.execute(
        "INSERT OR IGNORE INTO state VALUES (1, ?)",
        (start.isoformat(),),
    )
    db.commit()
    while True:
        with db:
            db.execute("BEGIN IMMEDIATE")
            start = date.fromisoformat(
                db.execute("SELECT start_day FROM state").fetchone()[0]
            )
            saved_slots = db.execute("SELECT slot FROM runs")
            completed = {row[0] for row in saved_slots}
            pending = [
                slot
                for slot in due_slots(start, now)
                if slot.isoformat() not in completed
            ]
            if not pending:
                return len(completed)
            day = pending[0].date()
            with client_factory() as client:
                payload = collect(client, day, datetime.now(MSK).date())
            observed = datetime.now(MSK).isoformat(timespec="seconds")
            row = db.execute(
                "INSERT INTO observations(day, collected_at, payload) "
                "VALUES (?, ?, ?)",
                (
                    day.isoformat(),
                    observed,
                    json.dumps(payload, ensure_ascii=False),
                ),
            )
            for slot in pending:
                if slot.date() != day:
                    break
                report = summary(slot, observed, payload)
                save_text(directory / f"{day}-{slot:%H%M}.md", report)
                db.execute(
                    "INSERT INTO runs VALUES (?, ?, ?)",
                    (slot.isoformat(), row.lastrowid, report),
                )
            export_trends(db, directory)


def main() -> int:
    """Run endpoint diagnostics or process pending collection slots."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--start-date",
        type=date.fromisoformat,
        help="first day on a new database",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="check endpoints without storing observations",
    )
    args = parser.parse_args()
    now = datetime.now(MSK)
    if args.start_date and args.start_date > now.date():
        parser.error("--start-date is in the future")
    logging.disable(logging.CRITICAL)

    try:
        if args.check:
            with client_factory() as client:
                payload = collect(client, now.date(), now.date())
            print("Garmin daily: OK")
            for key, result in payload.items():
                if key != "daily":
                    print(f"{key}: {result['status']}")
            return 0
        state = Path(os.environ.get("GARMIN_AGENT_STATE", ROOT))
        data = state / "data"
        reports = state / "reports"
        data.mkdir(parents=True, exist_ok=True)
        reports.mkdir(parents=True, exist_ok=True)
        with closing(
            sqlite3.connect(
                data / "health.sqlite3",
                timeout=1,
            )
        ) as db:
            db.execute("PRAGMA foreign_keys = ON")
            run(
                db,
                reports,
                now,
                args.start_date or now.date(),
                client_factory,
            )
        return 0
    except HttpError as exc:
        print(f"Garmin HTTP {exc.status_code}", file=sys.stderr)
    # Keep diagnostic output free of request data and secrets.
    except Exception as exc:  # noqa: BLE001
        print(f"Agent error: {type(exc).__name__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
