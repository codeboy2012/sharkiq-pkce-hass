"""Readable values from Shark cleaning report protobuf fields."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

SQ_FT_PER_M2 = 10.763910416709722


def _field_int(fields: dict[str, Any], key: str) -> int | None:
    value = fields.get(key)
    if isinstance(value, list) and value:
        value = value[0]
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _duration_text(minutes: int | None) -> str | None:
    if minutes is None:
        return None
    hours, mins = divmod(minutes, 60)
    if hours:
        return f"{hours} h {mins} min" if mins else f"{hours} h"
    return f"{mins} min"


def _area_text(area_m2: float | None, area_sq_ft: float | None) -> str | None:
    if area_m2 is None or area_sq_ft is None:
        return None
    return f"{area_m2:.2f} m² ({area_sq_ft:.0f} sq ft)"


def _iso_epoch(epoch: int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def derive_clean_report(report: dict[str, Any]) -> dict[str, Any]:
    """Return clear values for one raw cleaning report.

    Field 1 is the start time in epoch seconds.
    Field 2 is the duration in minutes.
    Field 8 is the cleaned area in 0.01 m² units.
    Raw fields stay in the result.
    """
    fields = report.get("fields") or {}
    if not isinstance(fields, dict):
        fields = {}
    started_epoch = _field_int(fields, "1")
    if started_epoch is not None and not (946684800 <= started_epoch <= 4102444800):
        started_epoch = None
    duration_minutes = _field_int(fields, "2")
    if duration_minutes is not None and duration_minutes < 0:
        duration_minutes = None
    area_raw = _field_int(fields, "8")
    area_m2 = round(area_raw / 100, 2) if area_raw is not None else None
    area_sq_ft = round(area_m2 * SQ_FT_PER_M2, 1) if area_m2 is not None else None
    ended_at = None
    if started_epoch is not None and duration_minutes is not None:
        ended_at = (
            datetime.fromtimestamp(started_epoch, tz=timezone.utc)
            + timedelta(minutes=duration_minutes)
        ).isoformat()
    reported_at = report.get("timestamp")
    if not reported_at and isinstance(report.get("timestamp_epoch"), int):
        reported_at = _iso_epoch(report["timestamp_epoch"])
    return {
        "started_at": _iso_epoch(started_epoch),
        "ended_at": ended_at,
        "reported_at": reported_at,
        "duration_minutes": duration_minutes,
        "duration": _duration_text(duration_minutes),
        "area_covered_m2": area_m2,
        "area_covered_sq_ft": area_sq_ft,
        "area_covered": _area_text(area_m2, area_sq_ft),
        "fields": fields,
    }
