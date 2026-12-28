"""Shark IQ (PKCE) services."""

from __future__ import annotations

import base64
from typing import Any

import voluptuous as vol

from homeassistant.components.vacuum import DOMAIN as VACUUM_DOMAIN
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
    service,
)

from .const import ATTR_ROOMS, DOMAIN
from .helpers import get_model, supports_explore, supports_mop
from .sharkiq_lib import Properties, SkegoxDevice

SERVICE_CLEAN_ROOM = "clean_room"
SERVICE_GET_DEVICE_DATA = "get_device_data"

DEFAULT_FILE_TOKENS = (
    "mard",
    "cleanreport",
    "cleaning_statistics",
    "floorrp",
    "visual_floor",
)


def _safe_json(value: Any) -> Any:
    """Convert device data to JSON-safe values."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, dict):
        return {str(key): _safe_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_safe_json(item) for item in value]
    return str(value)


def _matching_device_serials(hass: HomeAssistant, entity_id: str) -> set[str]:
    """Find device serial numbers behind an entity ID."""
    entity_entry = er.async_get(hass).async_get(entity_id)
    if entity_entry is None:
        return set()
    serials: set[str] = set()
    if entity_entry.device_id:
        device_entry = dr.async_get(hass).async_get(entity_entry.device_id)
        if device_entry is not None:
            for domain, identifier in device_entry.identifiers:
                if domain == DOMAIN:
                    serials.add(identifier)
    for entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is None:
            continue
        for serial in coordinator.shark_vacs:
            if entity_entry.unique_id == serial or entity_entry.unique_id.startswith(
                f"{serial}_"
            ):
                serials.add(serial)
    return serials


def _shadow_debug(device: Any) -> dict[str, Any]:
    """Return shadow keys and desired values to check writable names."""
    raw = getattr(device, "_raw", {}) or {}
    shadow = raw.get("shadow", {}) or {}
    properties = shadow.get("properties", {}) or {}
    reported = properties.get("reported", {}) or {}
    desired = properties.get("desired", {}) or {}
    telemetry = raw.get("telemetry", {}) or {}
    return _safe_json(
        {
            "reported_keys": sorted(reported),
            "desired": desired,
            "telemetry_keys": sorted(telemetry),
        }
    )


async def _async_get_device_data(
    hass: HomeAssistant, include_files: bool, file_names: list[str]
) -> dict[str, Any]:
    """Return safe diagnostic data for every configured Shark device."""
    devices_data: list[dict[str, Any]] = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is None:
            continue
        for serial, device in coordinator.shark_vacs.items():
            room_floor_map = getattr(device, "room_floor_map", {}) or {}
            reports = getattr(device, "clean_reports", None) or []
            snapshot: dict[str, Any] = {
                "name": device.name,
                "serial_number": device.serial_number,
                "backend": "skegox" if isinstance(device, SkegoxDevice) else "ayla",
                "model": get_model(device),
                "firmware": device.get_property_value(
                    Properties.ROBOT_FIRMWARE_VERSION
                ),
                "online": coordinator.device_is_online(serial),
                "supports_mop": supports_mop(device),
                "supports_explore": supports_explore(device),
                "rooms": list(getattr(device, "rooms", []) or []),
                "floor_id": getattr(device, "floor_id", None),
                "rooms_are_zones": getattr(device, "rooms_are_zones", False),
                "rooms_by_floor": _safe_json(room_floor_map),
                "map": {
                    "room_polygons": _safe_json(
                        getattr(device, "room_polygons", {}) or {}
                    ),
                    "no_go_zones": _safe_json(
                        getattr(device, "no_go_zones", []) or []
                    ),
                    "floor_plan_edges": len(
                        getattr(device, "floor_plan_edges", []) or []
                    ),
                    "floor_plan_doors": len(
                        getattr(device, "floor_plan_doors", []) or []
                    ),
                },
                "clean_reports": _safe_json(reports),
                "property_files": _safe_json(
                    getattr(device, "property_files", []) or []
                ),
                "properties": _safe_json(device.properties_full),
                "shadow_debug": _shadow_debug(device),
            }
            if include_files and isinstance(device, SkegoxDevice):
                api = coordinator.skegox_api
                if api is not None:
                    files: dict[str, str] = {}
                    listed = await api.list_property_files(device.serial_number)
                    for file_info in listed:
                        if not isinstance(file_info, dict):
                            continue
                        filename = str(file_info.get("name", "") or "")
                        haystack = " ".join(
                            str(file_info.get(key, "") or "")
                            for key in (
                                "name",
                                "propertyName",
                                "property",
                                "type",
                                "fileType",
                            )
                        ).lower()
                        if file_names:
                            if not any(
                                requested.lower() in haystack
                                or filename.lower() == requested.lower()
                                for requested in file_names
                            ):
                                continue
                        elif not any(token in haystack for token in DEFAULT_FILE_TOKENS):
                            continue
                        content = await api.fetch_file_entry(file_info)
                        if content is not None:
                            files[filename] = base64.b64encode(content).decode(
                                "ascii"
                            )
                    snapshot["files"] = files
            devices_data.append(snapshot)
    return {"devices": devices_data}


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register integration-level services."""
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_CLEAN_ROOM,
        entity_domain=VACUUM_DOMAIN,
        schema={
            vol.Required(ATTR_ROOMS): vol.All(
                cv.ensure_list, vol.Length(min=1), [cv.string]
            ),
        },
        func="async_clean_room",
    )

    async def _async_get_device_data_service(call: ServiceCall) -> dict[str, Any]:
        entity_id = call.data.get("entity_id")
        allowed_serials: set[str] | None = None
        if entity_id:
            allowed_serials = _matching_device_serials(hass, entity_id)
            if not allowed_serials:
                raise ServiceValidationError(
                    f"Could not find a Shark device for entity {entity_id}"
                )
        data = await _async_get_device_data(
            hass,
            bool(call.data.get("include_files", False)),
            list(call.data.get("file_names", []) or []),
        )
        if allowed_serials is not None:
            data["devices"] = [
                device
                for device in data["devices"]
                if device.get("serial_number") in allowed_serials
            ]
        return data

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_DEVICE_DATA,
        _async_get_device_data_service,
        schema=vol.Schema(
            {
                vol.Optional("entity_id"): cv.entity_id,
                vol.Optional("include_files", default=False): cv.boolean,
                vol.Optional("file_names"): vol.All(
                    cv.ensure_list, [cv.string]
                ),
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
