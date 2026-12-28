"""Shared helpers for Shark IQ entities."""

from __future__ import annotations

from typing import Any

from .sharkiq_lib import Properties, SharkIqVacuum, SkegoxDevice

MOP_MODEL_PREFIXES = (
    "RV24",
    "AV24",
    "UR24",
    "RV26",
    "AV26",
    "UR26",
    "RV27",
    "AV27",
    "UR27",
    "RV28",
    "AV28",
    "UR28",
    "RV29",
    "AV29",
    "UR29",
    "RV30",
    "AV30",
    "UR30",
)
MOP_NAME_WORDS = ("2-in-1", "2 in 1", "mop", "hydro", "wet clean")


def get_model(device: SharkIqVacuum | SkegoxDevice) -> str:
    """Return the best model number for a device."""
    return (
        getattr(device, "vac_model_number", None)
        or getattr(device, "oem_model_number", "")
        or ""
    )


def as_bool(value: Any) -> bool | None:
    """Convert common Shark values to a boolean."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"1", "true", "on", "yes", "active", "online", "charging", "docked"}:
            return True
        if text in {
            "0",
            "false",
            "off",
            "no",
            "inactive",
            "offline",
            "none",
            "not_attached",
            "unattached",
            "not_supported",
            "notsupported",
            "empty",
        }:
            return False
        return None
    try:
        return bool(int(value))
    except (TypeError, ValueError):
        return bool(value)


def property_reported(device: SharkIqVacuum | SkegoxDevice, prop_name: str) -> bool:
    """Return True when the device has a non-empty value for a property."""
    value = device.get_property_value(prop_name)
    return value is not None and value != ""


def supports_mop(device: SharkIqVacuum | SkegoxDevice) -> bool:
    """Return True when the device appears to support mopping."""
    if isinstance(device, SkegoxDevice):
        return device.supports_mop
    text = " ".join(
        str(part or "")
        for part in (
            getattr(device, "name", ""),
            get_model(device),
            getattr(device, "oem_model_number", ""),
        )
    ).lower()
    if any(word in text for word in MOP_NAME_WORDS):
        return True
    model = get_model(device).upper()
    if any(model.startswith(prefix) for prefix in MOP_MODEL_PREFIXES):
        return True
    for prop in (
        "MopPlateAttached",
        "WaterTankInstalled",
        "Flow_Mode",
        "Default_Flow_Mode",
        "pad_attach_status",
        "water_tank_attach_status",
    ):
        if property_reported(device, prop) and as_bool(device.get_property_value(prop)):
            return True
    return False


def supports_explore(device: SharkIqVacuum | SkegoxDevice) -> bool:
    """Return True when the device can start an explore/mapping run."""
    if isinstance(device, SkegoxDevice):
        return device.supports_explore
    for prop in ("ExploreStatus", "Robot_Room_List", "Areas_To_Clean"):
        if property_reported(device, prop):
            return True
    return False
