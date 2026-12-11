"""Shared timing deadlines for the state machine and read-only projections."""
from datetime import datetime, time, timedelta
from typing import NamedTuple

from .clock import APP_TIMEZONE, local_iso, parse_iso_datetime


class Deadline(NamedTuple):
    ended_at: str
    reason: str


def midnight_after(start: datetime) -> datetime:
    day = start.astimezone(APP_TIMEZONE).date()
    return datetime.combine(day + timedelta(days=1), time.min, APP_TIMEZONE)


def deadline_for(row, reference: datetime) -> Deadline | None:
    start = parse_iso_datetime(row["started_at"])
    if start is None:
        return None
    midnight = midnight_after(start)
    due = parse_iso_datetime(row["auto_stop_at"])
    if due is not None and due < midnight and due <= reference:
        return Deadline(row["auto_stop_at"], "auto_stop")
    if midnight <= reference:
        return Deadline(local_iso(midnight - timedelta(seconds=1)), "midnight")
    return None


def four_hour_due(row, reference: datetime) -> datetime | None:
    if row["segment_kind"] != "effective" or row["timer_check_reason"] is not None:
        return None
    start = parse_iso_datetime(row["started_at"])
    if start is None:
        return None
    threshold = start + timedelta(hours=4)
    cutoff = parse_iso_datetime(row["auto_stop_at"])
    if threshold <= reference < midnight_after(start) and (cutoff is None or threshold < cutoff):
        return threshold
    return None
