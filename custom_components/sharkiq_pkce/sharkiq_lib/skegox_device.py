"""Device model for Shark vacuums on the Skegox API."""

from __future__ import annotations

import base64
import json
import logging
import struct
from typing import TYPE_CHECKING, Any

from .const import AYLA_TO_SKEGOX_POWER, SKEGOX_TO_AYLA_POWER
from .sharkiq import ERROR_MESSAGES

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


class SkegoxDevice:
    """Shark vacuum represented by data from the Skegox API."""

    @staticmethod
    def extract_snd(registry: dict[str, Any]) -> str:
        bsn = registry.get("Battery_Serial_Num", "")
        return bsn.split("-")[-1] if "-" in bsn else bsn

    @staticmethod
    def _merge_properties(target: dict[str, Any], source: dict[str, Any], prefix: str = "") -> None:
        for key, value in source.items():
            prop_key = f"{prefix}{key}"
            target[prop_key] = value if isinstance(value, dict) else {"value": value}

    def __init__(self, api: SkegoxApi, device_data: dict[str, Any]) -> None:
        self._api = api
        self._raw = device_data
        metadata = device_data.get("metadata", {})
        registry = device_data.get("registry", {})
        telemetry = device_data.get("telemetry", {})
        connectivity = device_data.get("connectivityStatus", {})
        shadow = device_data.get("shadow", {})
        reported = shadow.get("properties", {}).get("reported", {})
        self._snd = device_data.get("_snd", "") or self.extract_snd(registry)
        self._dsn = self._snd
        self._name = metadata.get("deviceName", "Shark Robot")
        self._oem_model = registry.get("Device_Serial_Num", "")
        self._connection_status = "Online" if connectivity.get("connected") else "Offline"
        self.properties_full: dict[str, Any] = {}
        self._merge_properties(self.properties_full, telemetry, prefix="GET_")
        self._merge_properties(self.properties_full, reported, prefix="GET_")
        fw = registry.get("FW_VERSION", "")
        if fw:
            self.properties_full[PROP_ROBOT_FIRMWARE_VERSION] = {"value": fw}
        model = registry.get("Device_Model_Number", "")
        if model:
            self.properties_full[PROP_DEVICE_MODEL_NUMBER] = {"value": model}
        self._floor_id = ""
        self._rooms: list[str] = []
        self._room_name_map: dict[str, str] = {}
        self._room_polygons: dict[str, list[tuple[float, float]]] = {}
        self._no_go_zones: list[dict[str, Any]] = []
        self._mard_raw: dict[str, Any] | None = None
        self._has_areas_v3 = "AreasToClean_V3" in reported
        self._parse_room_list(reported)
        self._sync_room_property()
        _LOGGER.debug("Skegox properties for %s: %s", self._name, sorted(self.properties_full))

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
        model = self.get_property_value(PROP_DEVICE_MODEL_NUMBER)
        return str(model) if model else None

    @property
    def error_code(self) -> int | None:
        return self.get_property_value(PROP_ERROR_CODE)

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
    def room_polygons(self) -> dict[str, list[tuple[float, float]]]:
        return self._room_polygons

    @property
    def no_go_zones(self) -> list[dict[str, Any]]:
        return self._no_go_zones

    async def async_load_room_map(self) -> None:
        """Load room names and floor ID from the device's map file, if present."""
        try:
            files = await self._api.list_property_files(self._snd)
            names = [f.get("name", "") for f in files]
            _LOGGER.debug("Skegox property files for %s: %s", self._name, names)
            for candidate in ("MARD", "mard"):
                data = await self._api.fetch_property_file(self._snd, candidate)
                if data:
                    self.load_mard(data)
                    break
            _LOGGER.debug(
                "Skegox rooms for %s: floor=%s rooms=%s",
                self._name,
                self._floor_id,
                self._rooms,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Could not load room map for %s: %s", self._name, err)

    def load_mard(self, mard_body: bytes) -> None:
        """Parse MARD map data and populate room names."""
        try:
            parsed = json.loads(mard_body.decode("utf-8"))
            self._load_mard_json(parsed)
            return
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
        try:
            decoded = base64.b64decode(mard_body)
            self._load_mard_protobuf(decoded)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("MARD for %s: not valid JSON or base64 protobuf: %s", self._name, err)

    def _load_mard_json(self, parsed: dict[str, Any]) -> None:
        """Parse MARD JSON format."""
        self._mard_raw = parsed
        name_map: dict[str, str] = {}
        rooms: list[str] = []
        room_polygons: dict[str, list[tuple[float, float]]] = {}
        no_go_zones: list[dict[str, Any]] = []
        for area in parsed.get("areas", []):
            meta = area.get("area_meta_data", "") or ""
            points = _parse_points(area.get("points", []))
            if meta.startswith("UserRoom:"):
                robot_name = area.get("robot_room_name", "") or ""
                user_name = area.get("user_room_name", "") or ""
                if not robot_name and not user_name:
                    continue
                display_name = user_name or robot_name
                key = robot_name or display_name
                name_map[key] = display_name
                if display_name not in rooms:
                    rooms.append(display_name)
                if points:
                    room_polygons[display_name] = points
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
                    no_go_zones.append({"uuid": zone.get("uuid", ""), "points": points, "area_state": "blocking"})
        floor_id = parsed.get("floor_id")
        if isinstance(floor_id, str) and floor_id:
            self._floor_id = floor_id
        if rooms:
            self._rooms = rooms
            self._room_name_map = name_map
            self._sync_room_property()
        if room_polygons:
            self._room_polygons = room_polygons
        if no_go_zones:
            self._no_go_zones = no_go_zones
        _LOGGER.debug("MARD JSON for %s: floor=%s rooms=%s no_go=%d", self._name, self._floor_id, rooms, len(no_go_zones))

    def _load_mard_protobuf(self, data: bytes) -> None:
        """Parse base64-decoded protobuf room data."""
        pos = 0
        tag, pos = _read_varint(data, pos)
        if (tag >> 3) != 6:
            _LOGGER.debug("Protobuf MARD for %s: expected field 6, got %d", self._name, tag >> 3)
            return
        length, pos = _read_varint(data, pos)
        container = data[pos : pos + length]
        name_map: dict[str, str] = {}
        rooms: list[str] = []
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
                self._floor_id = field_data.decode("utf-8", errors="replace")
            elif fn == 15:
                room_name, points = _parse_room_protobuf(field_data)
                if room_name:
                    name_map[room_name] = room_name
                    if room_name not in rooms:
                        rooms.append(room_name)
                    if points:
                        self._room_polygons[room_name] = points
        if rooms:
            self._rooms = rooms
            self._room_name_map = name_map
            self._mard_raw = {"floor_id": self._floor_id, "areas": []}
            self._sync_room_property()
        _LOGGER.debug("MARD protobuf for %s: floor=%s rooms=%s", self._name, self._floor_id, rooms)

    def _sync_room_property(self) -> None:
        """Expose parsed MARD rooms through the shared Robot_Room_List property."""
        if self._rooms:
            value = ":".join([self._floor_id, *self._rooms])
            self.properties_full[PROP_ROBOT_ROOM_LIST] = {"value": value}

    def get_property_value(self, property_name: str | Any) -> Any:
        name = property_name.value if hasattr(property_name, "value") else property_name
        prop = self.properties_full.get(name)
        if prop is None and not name.startswith("GET_"):
            prop = self.properties_full.get(f"GET_{name}")
        if prop is None:
            return None
        value = prop.get("value") if isinstance(prop, dict) else prop
        if name in (PROP_POWER_MODE, "Power_Mode", "GET_Power_Mode") and value in SKEGOX_TO_AYLA_POWER:
            return SKEGOX_TO_AYLA_POWER[value]
        return value

    async def async_set_property_value(self, property_name: str | Any, value: Any) -> None:
        name = property_name.value if hasattr(property_name, "value") else property_name
        if name.startswith("GET_"):
            name = name[4:]
        if hasattr(value, "value"):
            value = value.value
        if name == "Power_Mode" and value in AYLA_TO_SKEGOX_POWER:
            value = AYLA_TO_SKEGOX_POWER[value]
        await self._api.set_desired_property(self._snd, name, value)

    async def async_set_operating_mode(self, mode: Any) -> None:
        mode_val = mode.value if hasattr(mode, "value") else mode
        await self._api.set_desired_property(self._snd, SET_OPERATING_MODE, mode_val)

    async def async_find_device(self) -> None:
        await self._api.set_desired_property(self._snd, SET_FIND_DEVICE, 1)

    async def async_clean_rooms(self, rooms: list[str]) -> None:
        await self._api.clean_rooms(snd=self._snd, rooms=rooms, floor_id=self._floor_id, use_v3=self._has_areas_v3)

    def _parse_room_list(self, reported: dict[str, Any]) -> None:
        room_list_raw = reported.get("Robot_Room_List", {})
        room_list_val = room_list_raw.get("value", room_list_raw) if isinstance(room_list_raw, dict) else room_list_raw
        if room_list_val and isinstance(room_list_val, str) and ":" in room_list_val:
            parts = room_list_val.split(":")
            self._floor_id = parts[0]
            self._rooms = parts[1:]
            return
        for prop_name in ("AreasToClean_V3", "AreasToClean_V2", "Areas_To_Clean"):
            floor_id, rooms = self._parse_areas_json(prop_name, reported)
            if rooms:
                self._floor_id = floor_id or ""
                self._rooms = rooms
                return

    def _parse_areas_json(self, prop_name: str, reported: dict[str, Any]) -> tuple[str | None, list[str] | None]:
        prop_data = reported.get(prop_name, {})
        prop_val = prop_data.get("value", prop_data) if isinstance(prop_data, dict) else prop_data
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
                rooms = [item.split(":", 1)[-1] if ":" in item else item for item in areas]
                return floor_id, rooms
        except (ValueError, TypeError):
            pass
        return None, None

    def update_from_response(self, device_data: dict[str, Any]) -> None:
        telemetry = device_data.get("telemetry", {})
        shadow = device_data.get("shadow", {})
        reported = shadow.get("properties", {}).get("reported", {})
        connectivity = device_data.get("connectivityStatus", {})
        self._connection_status = "Online" if connectivity.get("connected") else "Offline"
        for key, value in telemetry.items():
            self.properties_full[f"GET_{key}"] = {"value": value}
        for key, val_obj in reported.items():
            self.properties_full[f"GET_{key}"] = val_obj if isinstance(val_obj, dict) else {"value": val_obj}
        self._has_areas_v3 = "AreasToClean_V3" in reported
        self._parse_room_list(reported)
        self._sync_room_property()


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
        if isinstance(point, dict) and "x" in point and "y" in point:
            points.append((float(point["x"]), float(point["y"])))
        elif isinstance(point, (list, tuple)) and len(point) >= 2:
            points.append((float(point[0]), float(point[1])))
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
