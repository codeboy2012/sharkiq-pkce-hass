"""Device model for Shark vacuums on the Skegox API."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import json
import logging
import re
import struct
from typing import TYPE_CHECKING, Any

from .const import AYLA_TO_SKEGOX_POWER, SKEGOX_TO_AYLA_POWER
from .sharkiq import ERROR_MESSAGES
from .skegox_api import encode_zone_job

if TYPE_CHECKING:
    from .skegox_api import SkegoxApi

_LOGGER = logging.getLogger(__name__)

_COORD_SCALE = 50.0 / 3.0
_COORD_X_OFFSET = 134.5
_COORD_Y_OFFSET = 203.5

PROP_OPERATING_MODE = "GET_Operating_Mode"
PROP_CHARGING_STATUS = "GET_Charging_Status"
PROP_BATTERY_CAPACITY = "GET_Battery_Capacity"
PROP_ERROR_CODE = "GET_Error_Code"
PROP_POWER_MODE = "GET_Power_Mode"
PROP_RSSI = "GET_RSSI"
PROP_ROBOT_ROOM_LIST = "GET_Robot_Room_List"
PROP_LOW_LIGHT_MISSION = "GET_LowLightMission"
PROP_RECHARGE_RESUME = "GET_Recharge_Resume"
PROP_RECHARGING_TO_RESUME = "GET_Recharging_To_Resume"
PROP_ROBOT_FIRMWARE_VERSION = "GET_Robot_Firmware_Version"
PROP_DEVICE_MODEL_NUMBER = "GET_Device_Model_Number"
SET_OPERATING_MODE = "Operating_Mode"
SET_FIND_DEVICE = "Find_Device"

MOP_MARKER_PROPS = (
    "MopPlateAttached",
    "WaterTankInstalled",
    "Flow_Mode",
    "Default_Flow_Mode",
    "pad_attach_status",
    "water_tank_attach_status",
    "wet_clean_status",
    "pump_speed",
    "pad_wash",
    "pad_dry",
)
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

PROPERTY_ALIASES: dict[str, tuple[str, ...]] = {
    "Recharging_To_Resume": ("Recharging_To_Resume", "RechargingToResume"),
    "Recharge_Resume": ("Recharge_Resume", "Recharge_Resume_V2"),
    "Recharge_Resume_Status": ("Recharge_Resume_Status", "recharge_resume_status"),
    "CleanUntilBatteryLow": ("CleanUntilBatteryLow", "Clean_Until_Battery_Low"),
    "MopPlateAttached": ("MopPlateAttached", "Mop_Plate_Attached", "pad_attach_status"),
    "WaterTankInstalled": (
        "WaterTankInstalled",
        "Water_Tank_Installed",
        "water_tank_attach_status",
    ),
    "Water_Tank_Empty": ("Water_Tank_Empty", "water_level_status", "water_tank_empty"),
    "Flow_Mode": ("Flow_Mode", "flow_mode", "Default_Flow_Mode"),
    "DockedStatus": ("DockedStatus", "Docked_Status", "docked_status"),
    "LowLightMission": ("LowLightMission", "Low_Light_Mission", "low_light_mission"),
    "Robot_Volume_Setting": (
        "Robot_Volume_Setting",
        "Robot_Volume",
        "Robot_Volume_Control",
        "Volume",
    ),
}

PROPERTY_FILES_TO_SKIP = ("presignedUrl", "url", "downloadUrl")


def _norm_prop(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _extract_prop_value(prop: Any) -> Any:
    if isinstance(prop, dict):
        if "value" in prop:
            return prop["value"]
        if any(key in prop for key in ("base_type", "read_only", "updated_at")):
            return None
        return prop
    return prop


def _timestamp_from_value(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = int(value)
        if 946684800 <= number <= 4102444800:
            return number
        return None
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit() and len(text) in (10, 13):
            number = int(text)
            if len(text) == 13:
                number //= 1000
            if 946684800 <= number <= 4102444800:
                return number
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
    return None


class SkegoxDevice:
    """Shark vacuum represented by data from the Skegox API."""

    @staticmethod
    def extract_snd(registry: dict[str, Any]) -> str:
        """Extract the Skegox serial number from registry data."""
        bsn = registry.get("Battery_Serial_Num") or ""
        if isinstance(bsn, str) and bsn:
            return bsn.split("-")[-1] if "-" in bsn else bsn
        for key in (
            "Device_Serial_Num",
            "SND",
            "snd",
            "serialNumber",
            "serial_number",
            "dsn",
        ):
            value = registry.get(key)
            if isinstance(value, str) and value:
                if key == "Device_Serial_Num" and "_" in value:
                    continue
                return value.split("-")[-1] if key == "Battery_Serial_Num" else value
        return ""

    @staticmethod
    def _merge_properties(
        target: dict[str, Any], source: dict[str, Any], prefix: str = ""
    ) -> None:
        for key, value in source.items():
            prop_key = f"{prefix}{key}"
            target[prop_key] = value if isinstance(value, dict) else {"value": value}

    def __init__(self, api: SkegoxApi, device_data: dict[str, Any]) -> None:
        self._api = api
        self._raw = device_data
        metadata = device_data.get("metadata", {}) or {}
        registry = device_data.get("registry", {}) or {}
        telemetry = device_data.get("telemetry", {}) or {}
        connectivity = device_data.get("connectivityStatus", {}) or {}
        shadow = device_data.get("shadow", {}) or {}
        reported = shadow.get("properties", {}).get("reported", {}) or {}

        self._snd = (
            device_data.get("_snd", "")
            or self.extract_snd(registry)
            or str(device_data.get("deviceId", "") or "")
        )
        self._dsn = self._snd
        self._name = (
            metadata.get("deviceName")
            or metadata.get("name")
            or registry.get("Device_Name")
            or registry.get("deviceName")
            or "Shark Robot"
        )
        self._oem_model = registry.get("Device_Serial_Num", "") or ""
        self._model_number = (
            registry.get("Device_Model_Number")
            or metadata.get("model")
            or metadata.get("modelNumber")
            or ""
        )
        self._connection_status = (
            "Online" if connectivity.get("connected") else "Offline"
        )
        self.properties_full: dict[str, Any] = {}
        self._merge_properties(self.properties_full, telemetry, prefix="GET_")
        self._merge_properties(self.properties_full, reported, prefix="GET_")
        fw = (
            registry.get("FW_VERSION")
            or registry.get("Firmware_Version")
            or ""
        )
        if fw:
            self.properties_full[PROP_ROBOT_FIRMWARE_VERSION] = {"value": fw}
        model = (
            registry.get("Device_Model_Number")
            or metadata.get("model")
            or metadata.get("modelNumber")
            or ""
        )
        if model:
            self.properties_full[PROP_DEVICE_MODEL_NUMBER] = {"value": model}
            self._model_number = model

        self._floor_id = ""
        self._rooms: list[str] = []
        self._room_name_map: dict[str, str] = {}
        self._room_floor_map: dict[str, str] = {}
        self._room_polygons: dict[str, list[tuple[float, float]]] = {}
        self._no_go_zones: list[dict[str, Any]] = []
        self._mard_raw: dict[str, Any] | None = None
        self._rooms_are_zones = False
        self._has_area_rooms = False
        self._has_zone_rooms = False
        self._floor_maps: dict[str, dict[str, Any]] = {}
        self._floor_plan_raw: bytes | None = None
        self._floor_plan_edges: list[tuple[tuple[float, float], tuple[float, float]]] = []
        self._floor_plan_doors: list[tuple[tuple[float, float], tuple[float, float]]] = []
        self._property_files: list[dict[str, Any]] = []
        self._clean_reports: list[dict[str, Any]] = []
        self._has_areas_v3 = "AreasToClean_V3" in reported
        self._parse_room_list(reported)
        self._sync_room_property()
        _LOGGER.debug(
            "Skegox properties for %s: %s", self._name, sorted(self.properties_full)
        )

    @property
    def serial_number(self) -> str:
        return self._dsn

    @property
    def name(self) -> str:
        return self._name

    @property
    def oem_model_number(self) -> str:
        return self._oem_model

    @property
    def vac_model_number(self) -> str | None:
        model = (
            self.get_property_value(PROP_DEVICE_MODEL_NUMBER)
            or self._model_number
        )
        return str(model) if model else None

    @property
    def error_code(self) -> int | None:
        value = self.get_property_value(PROP_ERROR_CODE)
        try:
            return int(value) if value is not None and value != "" else None
        except (TypeError, ValueError):
            return None

    @property
    def error_text(self) -> str | None:
        err = self.error_code
        if err:
            return ERROR_MESSAGES.get(err, f"Unknown error ({err})")
        return None

    @property
    def connection_status(self) -> str:
        return self._connection_status

    @property
    def floor_id(self) -> str:
        return self._floor_id

    @property
    def rooms(self) -> list[str]:
        return self._rooms

    @property
    def room_name_map(self) -> dict[str, str]:
        return self._room_name_map

    @property
    def room_floor_map(self) -> dict[str, str]:
        return self._room_floor_map

    @property
    def room_polygons(self) -> dict[str, list[tuple[float, float]]]:
        return self._room_polygons

    @property
    def no_go_zones(self) -> list[dict[str, Any]]:
        return self._no_go_zones

    @property
    def floor_plan_edges(
        self,
    ) -> list[tuple[tuple[float, float], tuple[float, float]]]:
        return self._floor_plan_edges

    @property
    def floor_plan_doors(
        self,
    ) -> list[tuple[tuple[float, float], tuple[float, float]]]:
        return self._floor_plan_doors

    @property
    def has_map_data(self) -> bool:
        return bool(
            self._room_polygons
            or self._no_go_zones
            or self._floor_plan_edges
            or self._floor_plan_doors
        )

    @property
    def rooms_are_zones(self) -> bool:
        return self._rooms_are_zones

    @property
    def supports_mop(self) -> bool:
        text = f"{self._name} {self._model_number} {self._oem_model}".lower()
        if any(
            word in text
            for word in ("2-in-1", "2 in 1", "mop", "hydro", "wet clean")
        ):
            return True
        model = str(self._model_number or self._oem_model or "").upper()
        if any(model.startswith(prefix) for prefix in MOP_MODEL_PREFIXES):
            return True
        for prop in MOP_MARKER_PROPS:
            value = self.get_property_value(prop)
            if value is None or value == "":
                continue
            if isinstance(value, bool):
                if value:
                    return True
                continue
            if isinstance(value, (int, float)) and value != 0:
                return True
            if isinstance(value, str) and value.strip().lower() not in {
                "0",
                "off",
                "false",
                "no",
                "none",
                "empty",
                "not_attached",
                "unattached",
                "not_supported",
                "notsupported",
            }:
                return True
        return False

    @property
    def supports_explore(self) -> bool:
        if self.has_map_data or self._rooms:
            return True
        for prop in ("ExploreStatus", "Robot_Room_List", "Areas_To_Clean"):
            value = self.get_property_value(prop)
            if value is not None and value != "":
                return True
        return False

    @property
    def property_files(self) -> list[dict[str, Any]]:
        return self._property_files

    @property
    def clean_reports(self) -> list[dict[str, Any]]:
        return self._clean_reports

    @property
    def last_clean_report(self) -> dict[str, Any] | None:
        return self._clean_reports[0] if self._clean_reports else None

    @property
    def has_areas_v3(self) -> bool:
        return self._has_areas_v3

    @property
    def mard_data(self) -> dict[str, Any] | None:
        return self._mard_raw

    async def async_load_room_map(self) -> None:
        """Load maps, floor plan, and cleaning reports for this device."""
        try:
            files = await self._api.list_property_files(self._snd)
            self._property_files = [
                {
                    key: value
                    for key, value in file_info.items()
                    if key not in PROPERTY_FILES_TO_SKIP
                }
                for file_info in files
                if isinstance(file_info, dict)
            ]
            names = [f.get("name", "") for f in files if isinstance(f, dict)]
            _LOGGER.debug("Skegox property files for %s: %s", self._name, names)

            loaded_mard = False
            for candidate in ("MARD", "mard", "zones"):
                matches = await self._api.fetch_property_files(self._snd, candidate)
                if matches:
                    for file_info, body in sorted(
                        matches, key=lambda item: str(item[0].get("name", ""))
                    ):
                        self.load_mard(body)
                        loaded_mard = True
                    if loaded_mard:
                        break

            for candidate in (
                "floorRPfile1",
                "Visual_Floor_1",
                "GET_Visual_Floor_1",
                "Persistent_Floor_1",
                "floorPMfile1",
            ):
                matches = await self._api.fetch_property_files(self._snd, candidate)
                if matches:
                    self.parse_floor_plan(matches[-1][1])
                    break

            reports: list[dict[str, Any]] = []
            for candidate in (
                "cleanreportfile1",
                "Cleaning_Statistics",
                "GET_Cleaning_Statistics",
                "cleanreport",
            ):
                matches = await self._api.fetch_property_files(self._snd, candidate)
                if matches:
                    for file_info, body in matches:
                        reports.append(self._parse_clean_report(body, file_info))
                    if reports:
                        break
            if reports:
                reports.sort(
                    key=lambda report: (
                        report.get("timestamp_epoch") or 0,
                        report.get("filename", ""),
                    ),
                    reverse=True,
                )
                self._clean_reports = reports

            _LOGGER.debug(
                "Loaded data for %s: floor=%s rooms=%s zones=%s edges=%d doors=%d reports=%d",
                self._name,
                self._floor_id,
                self._rooms,
                len(self._no_go_zones),
                len(self._floor_plan_edges),
                len(self._floor_plan_doors),
                len(self._clean_reports),
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Could not load device files for %s: %s", self._name, err)

    def load_mard(self, mard_body: bytes) -> None:
        """Parse MARD map data in JSON, base64 protobuf, or raw protobuf form."""
        try:
            parsed = json.loads(mard_body.decode("utf-8"))
            if isinstance(parsed, dict):
                self._load_mard_json(parsed)
                return
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
        decoded_options: list[bytes] = []
        try:
            decoded = base64.b64decode(mard_body, validate=False)
            if decoded:
                decoded_options.append(decoded)
        except Exception:  # noqa: BLE001
            pass
        decoded_options.append(mard_body)
        for decoded in decoded_options:
            try:
                before = (
                    len(self._rooms),
                    len(self._room_polygons),
                    len(self._no_go_zones),
                    self._floor_id,
                )
                self._load_mard_protobuf(decoded)
                after = (
                    len(self._rooms),
                    len(self._room_polygons),
                    len(self._no_go_zones),
                    self._floor_id,
                )
                if after != before:
                    return
            except Exception:  # noqa: BLE001
                continue
        _LOGGER.debug("MARD for %s: not valid JSON or protobuf", self._name)

    def _merge_map_data(
        self,
        floor_id: str,
        rooms_local: dict[str, list[tuple[float, float]]],
        no_go_zones: list[dict[str, Any]],
        *,
        zone_rooms: bool = False,
    ) -> None:
        if floor_id:
            if not self._floor_id:
                self._floor_id = floor_id
        else:
            floor_id = self._floor_id or "unknown"
        if rooms_local:
            if zone_rooms:
                self._has_zone_rooms = True
            else:
                self._has_area_rooms = True
            for room_name, points in rooms_local.items():
                self._room_name_map[room_name] = room_name
                self._room_floor_map[room_name] = floor_id
                if room_name not in self._rooms:
                    self._rooms.append(room_name)
                if points:
                    self._room_polygons[room_name] = points
        if no_go_zones:
            self._no_go_zones.extend(no_go_zones)
        self._rooms_are_zones = self._has_zone_rooms and not self._has_area_rooms
        if rooms_local:
            self._sync_room_property()

    def _load_mard_json(self, parsed: dict[str, Any]) -> None:
        """Parse MARD JSON format, including older named goZones rooms."""
        self._mard_raw = parsed
        floor_id = parsed.get("floor_id")
        floor_id = floor_id if isinstance(floor_id, str) else ""
        rooms_local: dict[str, list[tuple[float, float]]] = {}
        no_go_zones: list[dict[str, Any]] = []

        for area in parsed.get("areas", []) or []:
            if not isinstance(area, dict):
                continue
            meta = area.get("area_meta_data", "") or ""
            points = _parse_points(area.get("points", []))
            if meta.startswith("UserRoom:"):
                robot_name = area.get("robot_room_name", "") or ""
                user_name = area.get("user_room_name", "") or ""
                display_name = user_name or robot_name
                if not display_name:
                    continue
                rooms_local[display_name] = points
            elif meta.startswith("UserNoGo:") and points:
                uuid_val = meta.split(":", 1)[1] if ":" in meta else ""
                no_go_zones.append(
                    {
                        "uuid": uuid_val,
                        "points": points,
                        "area_state": area.get("area_state", "blocking"),
                    }
                )

        for zone in parsed.get("noGoZones", []) or []:
            if isinstance(zone, dict):
                points = _parse_points(zone.get("points", []))
                if points:
                    no_go_zones.append(
                        {
                            "uuid": zone.get("uuid", ""),
                            "points": points,
                            "area_state": "blocking",
                        }
                    )

        zone_rooms: dict[str, list[tuple[float, float]]] = {}
        for zone in parsed.get("goZones", []) or []:
            if not isinstance(zone, dict):
                continue
            name = zone.get("name") or zone.get("room_name") or zone.get("user_room_name")
            if not isinstance(name, str) or not name.strip():
                continue
            zone_rooms[name] = _parse_points(zone.get("points", []))

        if not rooms_local and zone_rooms:
            rooms_local = zone_rooms
            self._merge_map_data(floor_id, rooms_local, no_go_zones, zone_rooms=True)
        else:
            self._merge_map_data(floor_id, rooms_local, no_go_zones)

        self._floor_maps[floor_id or self._floor_id or "unknown"] = {
            "rooms": list(rooms_local),
            "polygons": rooms_local,
            "no_go_zones": no_go_zones,
        }
        _LOGGER.debug(
            "MARD JSON for %s: floor=%s rooms=%s no_go=%d zones_are_rooms=%s",
            self._name,
            floor_id,
            list(rooms_local),
            len(no_go_zones),
            self._rooms_are_zones,
        )

    def _load_mard_protobuf(self, data: bytes) -> None:
        """Parse base64-decoded or raw protobuf MARD data."""
        pos = 0
        tag, pos = _read_varint(data, pos)
        if (tag >> 3) != 6:
            raise ValueError(f"unexpected first protobuf field {tag >> 3}")
        length, pos = _read_varint(data, pos)
        container = data[pos : pos + length]
        floor_id = self._floor_id
        rooms_local: dict[str, list[tuple[float, float]]] = {}
        no_go_zones: list[dict[str, Any]] = []
        cp = 0
        while cp < len(container):
            tag, cp = _read_varint(container, cp)
            fn = tag >> 3
            wt = tag & 7
            if wt != 2:
                cp = _skip_protobuf_field(container, cp, wt)
                continue
            field_len, cp = _read_varint(container, cp)
            field_data = container[cp : cp + field_len]
            cp += field_len
            if fn == 3:
                floor_id = field_data.decode("utf-8", errors="replace")
            elif fn == 15:
                room_name, points = _parse_room_protobuf(field_data)
                if room_name:
                    rooms_local[room_name] = points
            elif fn == 16:
                uuid_val, zone_points, _zone_type = _parse_nogo_protobuf(field_data)
                if zone_points:
                    no_go_zones.append(
                        {
                            "uuid": uuid_val,
                            "points": zone_points,
                            "area_state": "blocking",
                        }
                    )
        self._merge_map_data(floor_id, rooms_local, no_go_zones)
        if rooms_local:
            self._mard_raw = {"floor_id": self._floor_id, "areas": []}
        _LOGGER.debug(
            "MARD protobuf for %s: floor=%s rooms=%s no_go=%d",
            self._name,
            floor_id,
            list(rooms_local),
            len(no_go_zones),
        )

    def parse_floor_plan(self, data: bytes) -> None:
        """Parse floorRPfile1 / Visual_Floor_1 protobuf edges and doors."""
        self._floor_plan_raw = data
        try:
            self._parse_floor_plan_protobuf(data)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Floor plan parse failed for %s: %s", self._name, err)

    def _parse_floor_plan_protobuf(self, data: bytes) -> None:
        cp = 0
        field_28_entries: list[bytes] = []
        while cp < len(data):
            tag, cp = _read_varint(data, cp)
            fn = tag >> 3
            wt = tag & 7
            if wt == 2:
                length, cp = _read_varint(data, cp)
                entry = data[cp : cp + length]
                cp += length
                if fn == 28:
                    field_28_entries.append(entry)
            elif wt == 0:
                _, cp = _read_varint(data, cp)
            elif wt == 1:
                cp += 8
            elif wt == 5:
                cp += 4
            else:
                break
        edges: list[tuple[tuple[float, float], tuple[float, float]]] = []
        doors: list[tuple[tuple[float, float], tuple[float, float]]] = []
        for entry in field_28_entries:
            edge_type, points = _parse_floor_edge_entry(entry)
            if len(points) < 2:
                continue
            if edge_type == "door":
                doors.append((points[0], points[1]))
            elif edge_type == "edge":
                for index in range(len(points) - 1):
                    edges.append((points[index], points[index + 1]))
        if edges:
            self._floor_plan_edges = edges
        if doors:
            self._floor_plan_doors = doors

    def _parse_clean_report(
        self, data: bytes, file_info: dict[str, Any]
    ) -> dict[str, Any]:
        filename = str(file_info.get("name", "") or "")
        timestamp_epoch: int | None = None
        match = re.search(r"(\d{10})", filename)
        if match:
            candidate = int(match.group(1))
            if 946684800 <= candidate <= 4102444800:
                timestamp_epoch = candidate
        if timestamp_epoch is None:
            for key in (
                "lastModified",
                "updatedAt",
                "createdAt",
                "timestamp",
                "date",
                "time",
            ):
                parsed = _timestamp_from_value(file_info.get(key))
                if parsed is not None:
                    timestamp_epoch = parsed
                    break
        timestamp = (
            datetime.fromtimestamp(timestamp_epoch, tz=timezone.utc).isoformat()
            if timestamp_epoch is not None
            else None
        )
        return {
            "filename": filename,
            "timestamp": timestamp,
            "timestamp_epoch": timestamp_epoch,
            "size": len(data),
            "fields": _decode_protobuf(data),
            "hex": data[:64].hex(),
            "file": {
                key: value
                for key, value in file_info.items()
                if key not in PROPERTY_FILES_TO_SKIP
            },
        }

    def _sync_room_property(self) -> None:
        """Expose parsed rooms through the shared Robot_Room_List property."""
        if self._rooms:
            value = ":".join([self._floor_id, *self._rooms])
            self.properties_full[PROP_ROBOT_ROOM_LIST] = {"value": value}

    def _lookup_property(self, name: str) -> Any:
        candidates: list[str] = []
        for alias in PROPERTY_ALIASES.get(name, (name,)):
            candidates.extend([alias, f"GET_{alias}", f"SET_{alias}"])
        for candidate in candidates:
            if candidate in self.properties_full:
                return _extract_prop_value(self.properties_full[candidate])
        normalized_names = {
            _norm_prop(name),
            *(_norm_prop(alias) for alias in PROPERTY_ALIASES.get(name, ())),
        }
        for key, prop in self.properties_full.items():
            key_name = key[4:] if key.upper().startswith(("GET_", "SET_")) else key
            if _norm_prop(key_name) in normalized_names:
                return _extract_prop_value(prop)
        return None

    def get_property_value(self, property_name: str | Any) -> Any:
        name = property_name.value if hasattr(property_name, "value") else property_name
        name = str(name)
        if name.upper().startswith("GET_"):
            name = name[4:]
        value = self._lookup_property(name)
        if value is None:
            return None
        if _norm_prop(name) == "powermode":
            try:
                if value in SKEGOX_TO_AYLA_POWER:
                    return SKEGOX_TO_AYLA_POWER[value]
            except TypeError:
                return value
        return value

    async def async_set_property_value(self, property_name: str | Any, value: Any) -> None:
        name = property_name.value if hasattr(property_name, "value") else str(property_name)
        if name.startswith("GET_"):
            name = name[4:]
        if hasattr(value, "value"):
            value = value.value
        if _norm_prop(name) == "powermode":
            try:
                if value in AYLA_TO_SKEGOX_POWER:
                    value = AYLA_TO_SKEGOX_POWER[value]
            except TypeError:
                pass
        await self._api.set_desired_property(self._snd, name, value)

    async def async_set_operating_mode(self, mode: Any) -> None:
        mode_val = mode.value if hasattr(mode, "value") else mode
        await self._api.set_desired_property(self._snd, SET_OPERATING_MODE, mode_val)

    async def async_find_device(self) -> None:
        await self._api.set_desired_property(self._snd, SET_FIND_DEVICE, 1)

    async def async_clean_rooms(self, rooms: list[str]) -> None:
        floor_id = next(
            (
                self._room_floor_map.get(room)
                for room in rooms
                if self._room_floor_map.get(room)
            ),
            self._floor_id,
        )
        if self._rooms_are_zones:
            job = encode_zone_job(rooms, floor_id)
            await self._api.set_desired_properties(
                self._snd,
                {"Areas_To_Clean": job, "Operating_Mode": 2},
            )
            return
        await self._api.clean_rooms(
            snd=self._snd,
            rooms=rooms,
            floor_id=floor_id,
            use_v3=self._has_areas_v3,
        )

    def _parse_room_list(self, reported: dict[str, Any]) -> None:
        room_list_raw = reported.get("Robot_Room_List", {})
        room_list_val = (
            room_list_raw.get("value", room_list_raw)
            if isinstance(room_list_raw, dict)
            else room_list_raw
        )
        if room_list_val and isinstance(room_list_val, str) and ":" in room_list_val:
            parts = room_list_val.split(":")
            if not self._floor_id:
                self._floor_id = parts[0]
            for room in parts[1:]:
                if room and room not in self._rooms:
                    self._rooms.append(room)
                    self._room_name_map[room] = room
            return
        for prop_name in ("AreasToClean_V3", "AreasToClean_V2", "Areas_To_Clean"):
            floor_id, rooms = self._parse_areas_json(prop_name, reported)
            if rooms:
                if floor_id and not self._floor_id:
                    self._floor_id = floor_id
                for room in rooms:
                    if room not in self._rooms:
                        self._rooms.append(room)
                        self._room_name_map[room] = room
                        if floor_id:
                            self._room_floor_map[room] = floor_id
                return

    def _parse_areas_json(
        self, prop_name: str, reported: dict[str, Any]
    ) -> tuple[str | None, list[str] | None]:
        prop_data = reported.get(prop_name, {})
        prop_val = (
            prop_data.get("value", prop_data)
            if isinstance(prop_data, dict)
            else prop_data
        )
        if not prop_val:
            return None, None
        try:
            parsed = json.loads(prop_val) if isinstance(prop_val, str) else prop_val
            if not isinstance(parsed, dict):
                return None, None
            floor_id = parsed.get("floor_id", "")
            areas = parsed.get("areas_to_clean", {})
            if isinstance(areas, dict):
                all_rooms: list[str] = []
                for room_list in areas.values():
                    if isinstance(room_list, list):
                        all_rooms.extend(room_list)
                if all_rooms:
                    return floor_id, all_rooms
            elif isinstance(areas, list):
                rooms = [
                    item.split(":", 1)[-1] if ":" in item else item
                    for item in areas
                ]
                return floor_id, rooms
        except (ValueError, TypeError):
            pass
        return None, None

    def update_from_response(self, device_data: dict[str, Any]) -> None:
        telemetry = device_data.get("telemetry", {}) or {}
        shadow = device_data.get("shadow", {}) or {}
        reported = shadow.get("properties", {}).get("reported", {}) or {}
        connectivity = device_data.get("connectivityStatus", {}) or {}
        self._connection_status = (
            "Online" if connectivity.get("connected") else "Offline"
        )
        for key, value in telemetry.items():
            self.properties_full[f"GET_{key}"] = {"value": value}
        for key, val_obj in reported.items():
            self.properties_full[f"GET_{key}"] = (
                val_obj if isinstance(val_obj, dict) else {"value": val_obj}
            )
        self._has_areas_v3 = "AreasToClean_V3" in reported
        self._parse_room_list(reported)
        self._sync_room_property()


def _decode_chunk(chunk: bytes, depth: int) -> Any:
    try:
        text = chunk.decode("utf-8")
        if text and all(char.isprintable() or char in "\r\n\t" for char in text):
            return text
    except UnicodeDecodeError:
        pass
    if depth < 4 and chunk:
        nested = _decode_protobuf(chunk, depth + 1)
        if nested:
            return nested
    return {"hex": chunk[:64].hex(), "length": len(chunk)}


def _add_proto_value(result: dict[str, Any], key: int, value: Any) -> None:
    text_key = str(key)
    if text_key in result:
        existing = result[text_key]
        if isinstance(existing, list):
            existing.append(value)
        else:
            result[text_key] = [existing, value]
    else:
        result[text_key] = value


def _decode_protobuf(data: bytes, depth: int = 0) -> dict[str, Any]:
    """Decode a protobuf message into a readable dictionary."""
    result: dict[str, Any] = {}
    pos = 0
    while pos < len(data):
        try:
            tag, pos = _read_varint(data, pos)
        except Exception:  # noqa: BLE001
            break
        if tag == 0:
            break
        fn = tag >> 3
        wt = tag & 7
        try:
            if wt == 0:
                value, pos = _read_varint(data, pos)
            elif wt == 1:
                if pos + 8 > len(data):
                    break
                value = struct.unpack("<d", data[pos : pos + 8])[0]
                pos += 8
            elif wt == 2:
                length, pos = _read_varint(data, pos)
                chunk = data[pos : pos + length]
                if len(chunk) < length:
                    break
                pos += length
                value = _decode_chunk(chunk, depth)
            elif wt == 5:
                if pos + 4 > len(data):
                    break
                value = struct.unpack("<f", data[pos : pos + 4])[0]
                pos += 4
            else:
                break
        except Exception:  # noqa: BLE001
            break
        _add_proto_value(result, fn, value)
    return result


def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    """Read a protobuf varint, returning (value, new_position)."""
    result = 0
    shift = 0
    while pos < len(data):
        byte = data[pos]
        result |= (byte & 0x7F) << shift
        pos += 1
        if (byte & 0x80) == 0:
            break
        shift += 7
    return result, pos


def _skip_protobuf_field(data: bytes, pos: int, wt: int) -> int:
    """Skip a protobuf field value based on wire type."""
    if wt == 0:
        _, pos = _read_varint(data, pos)
    elif wt == 1:
        pos += 8
    elif wt == 5:
        pos += 4
    else:
        raise ValueError(f"Unexpected wire type {wt}")
    return pos


def _transform_coord(x: float, y: float) -> tuple[float, float]:
    """Transform protobuf grid coordinates to map coordinates."""
    return (-_COORD_SCALE * x + _COORD_X_OFFSET, _COORD_SCALE * y + _COORD_Y_OFFSET)


def _parse_points(raw_points: Any) -> list[tuple[float, float]]:
    """Parse map polygon points from list or object format."""
    points: list[tuple[float, float]] = []
    if not isinstance(raw_points, list):
        return points
    for point in raw_points:
        try:
            if isinstance(point, dict) and "x" in point and "y" in point:
                points.append((float(point["x"]), float(point["y"])))
            elif isinstance(point, (list, tuple)) and len(point) >= 2:
                points.append((float(point[0]), float(point[1])))
        except (TypeError, ValueError):
            continue
    return points


def _parse_room_protobuf(data: bytes) -> tuple[str, list[tuple[float, float]]]:
    """Parse one room entry from a protobuf MARD file."""
    rp = 0
    room_name = ""
    points: list[tuple[float, float]] = []
    while rp < len(data):
        tag, rp = _read_varint(data, rp)
        fn = tag >> 3
        wt = tag & 7
        if wt != 2:
            rp = _skip_protobuf_field(data, rp, wt)
            continue
        field_len, rp = _read_varint(data, rp)
        field_data = data[rp : rp + field_len]
        rp += field_len
        if fn == 2:
            room_name = field_data.decode("utf-8", errors="replace")
        elif fn == 4:
            pp = 0
            while pp < len(field_data):
                ptag, pp = _read_varint(field_data, pp)
                pwt = ptag & 7
                if pwt != 2:
                    pp = _skip_protobuf_field(field_data, pp, pwt)
                    continue
                plen, pp = _read_varint(field_data, pp)
                pdata = field_data[pp : pp + plen]
                pp += plen
                if len(pdata) >= 10:
                    x_raw = struct.unpack("<f", pdata[1:5])[0]
                    y_raw = struct.unpack("<f", pdata[6:10])[0]
                    points.append(_transform_coord(x_raw, y_raw))
    return room_name, points


def _parse_nogo_protobuf(
    data: bytes,
) -> tuple[str, list[tuple[float, float]], str]:
    """Parse one no-go zone entry from a protobuf MARD file."""
    np = 0
    uuid_val = ""
    zone_type = ""
    points: list[tuple[float, float]] = []
    while np < len(data):
        tag, np = _read_varint(data, np)
        fn = tag >> 3
        wt = tag & 7
        if wt == 0:
            _, np = _read_varint(data, np)
            continue
        if wt != 2:
            np = _skip_protobuf_field(data, np, wt)
            continue
        field_len, np = _read_varint(data, np)
        field_data = data[np : np + field_len]
        np += field_len
        if fn in (2, 3):
            uuid_val = field_data.decode("utf-8", errors="replace")
        elif fn == 16:
            zone_type = field_data.decode("utf-8", errors="replace")
        elif fn == 4:
            pp = 0
            while pp < len(field_data):
                ptag, pp = _read_varint(field_data, pp)
                pwt = ptag & 7
                if pwt != 2:
                    pp = _skip_protobuf_field(field_data, pp, pwt)
                    continue
                plen, pp = _read_varint(field_data, pp)
                pdata = field_data[pp : pp + plen]
                pp += plen
                if len(pdata) >= 10:
                    x_raw = struct.unpack("<f", pdata[1:5])[0]
                    y_raw = struct.unpack("<f", pdata[6:10])[0]
                    points.append(_transform_coord(x_raw, y_raw))
    return uuid_val, points, zone_type


def _parse_floor_edge_entry(
    entry: bytes,
) -> tuple[str, list[tuple[float, float]]]:
    """Parse one edge/door entry from floor-plan field 28."""
    ep = 0
    edge_type = ""
    points: list[tuple[float, float]] = []
    while ep < len(entry):
        tag, ep = _read_varint(entry, ep)
        fn = tag >> 3
        wt = tag & 7
        if wt == 2:
            length, ep = _read_varint(entry, ep)
            fd = entry[ep : ep + length]
            ep += length
            if fn == 2:
                edge_type = fd.decode("utf-8", errors="replace")
            elif fn == 4:
                pp = 0
                while pp < len(fd):
                    ptag, pp = _read_varint(fd, pp)
                    pwt = ptag & 7
                    if pwt == 2:
                        plen, pp = _read_varint(fd, pp)
                        pdata = fd[pp : pp + plen]
                        pp += plen
                        if len(pdata) >= 10:
                            x_raw = struct.unpack("<f", pdata[1:5])[0]
                            y_raw = struct.unpack("<f", pdata[6:10])[0]
                            points.append((x_raw * 100, y_raw * 100))
                    elif pwt == 0:
                        _, pp = _read_varint(fd, pp)
                    else:
                        break
        elif wt == 0:
            _, ep = _read_varint(entry, ep)
        else:
            break
    return edge_type, points
