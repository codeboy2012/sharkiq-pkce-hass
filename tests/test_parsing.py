"""Tests for Shark IQ parsing and cross-model command formats."""

from __future__ import annotations

import asyncio
import base64
import importlib
import importlib.util
import pathlib
import struct
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
LIB_DIR = ROOT / "custom_components" / "sharkiq_pkce" / "sharkiq_lib"


def _load_modules():
    aiohttp = types.ModuleType("aiohttp")

    class ClientSession:  # pragma: no cover - test stub
        pass

    class ClientTimeout:  # pragma: no cover - test stub
        def __init__(self, *args, **kwargs):
            pass

    aiohttp.ClientSession = ClientSession
    aiohttp.ClientTimeout = ClientTimeout
    sys.modules.setdefault("aiohttp", aiohttp)

    pkg = types.ModuleType("sharkiq_lib")
    pkg.__path__ = [str(LIB_DIR)]
    sys.modules["sharkiq_lib"] = pkg

    sharkiq = types.ModuleType("sharkiq_lib.sharkiq")
    sharkiq.ERROR_MESSAGES = {1: "Side wheel is stuck"}
    sys.modules["sharkiq_lib.sharkiq"] = sharkiq

    api = importlib.import_module("sharkiq_lib.skegox_api")
    device = importlib.import_module("sharkiq_lib.skegox_device")
    return api, device


API, DEVICE = _load_modules()

REPORT_PATH = ROOT / "custom_components" / "sharkiq_pkce" / "report.py"
_REPORT_SPEC = importlib.util.spec_from_file_location("sharkiq_report", REPORT_PATH)
REPORT = importlib.util.module_from_spec(_REPORT_SPEC)
_REPORT_SPEC.loader.exec_module(REPORT)


def _make_device(name: str = "TestBot"):
    return DEVICE.SkegoxDevice(
        None,
        {
            "_snd": "SND000000000001",
            "metadata": {"deviceName": name},
            "registry": {},
            "shadow": {"properties": {"reported": {}}},
        },
    )


def _varint(value: int) -> bytes:
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _pb(field: int, data: bytes) -> bytes:
    return _varint(field << 3 | 2) + _varint(len(data)) + data


class ParsingTests(unittest.TestCase):
    def test_encode_zone_job(self):
        job = base64.b64decode(API.encode_zone_job(["Kitchen", "Café"], "1A2B3C4D"))
        self.assertEqual(
            job,
            b"\x80\x01\x0b"
            b"\xca\x02\x1a"
            b"\x0a\x07Kitchen"
            b"\x0a\x05Caf\xc3\xa9"
            b"\x1a\x081A2B3C4D",
        )

    def test_go_zones_are_rooms(self):
        device = _make_device()
        device._load_mard_json(
            {
                "floor_id": "ABC12345",
                "goZones": [
                    {"name": "Kitchen", "points": [[0, 0], [1, 0], [1, 1]]},
                    {"name": "Hall", "points": [[2, 2], [3, 2], [3, 3]]},
                ],
                "noGoZones": [{"points": [[0, 0], [1, 0], [1, 1]]}],
            }
        )
        self.assertEqual(device.rooms, ["Kitchen", "Hall"])
        self.assertTrue(device.rooms_are_zones)
        self.assertEqual(device.floor_id, "ABC12345")
        self.assertEqual(len(device.room_polygons), 2)
        self.assertEqual(len(device.no_go_zones), 1)
        captured = {}

        class FakeApi:
            async def set_desired_properties(self, snd, values):
                captured["snd"] = snd
                captured["values"] = values

            async def clean_rooms(self, **kwargs):
                captured["clean_rooms"] = kwargs

        device._api = FakeApi()
        asyncio.run(device.async_clean_rooms(["Kitchen"]))
        self.assertEqual(captured["values"]["Operating_Mode"], 2)
        self.assertEqual(
            captured["values"]["Areas_To_Clean"],
            API.encode_zone_job(["Kitchen"], "ABC12345"),
        )
        self.assertNotIn("clean_rooms", captured)

    def test_modern_area_map_still_wins(self):
        device = _make_device()
        device._load_mard_json(
            {
                "floor_id": "FLOOR1",
                "areas": [
                    {
                        "area_meta_data": "UserRoom:AZ_1",
                        "robot_room_name": "AZ_1",
                        "user_room_name": "Kitchen",
                        "points": [{"x": 0, "y": 0}, {"x": 1, "y": 0}, {"x": 1, "y": 1}],
                    }
                ],
                "goZones": [{"name": "Hall", "points": [[2, 2], [3, 2], [3, 3]]}],
            }
        )
        self.assertEqual(device.rooms, ["Kitchen"])
        self.assertFalse(device.rooms_are_zones)

    def test_floor_plan_edges(self):
        def point(x: float, y: float) -> bytes:
            return b"\x0d" + struct.pack("<f", x) + b"\x15" + struct.pack("<f", y)

        geometry = _pb(1, point(1.0, 2.0)) + _pb(1, point(3.0, 4.0))
        entry = _pb(2, b"edge") + _pb(4, geometry)
        data = _pb(28, entry)
        device = _make_device()
        device.parse_floor_plan(data)
        self.assertEqual(len(device.floor_plan_edges), 1)
        self.assertEqual(device.floor_plan_edges[0], ((100.0, 200.0), (300.0, 400.0)))

    def test_clean_report_and_timestamp(self):
        device = _make_device()
        report = device._parse_clean_report(
            b"\x08\x96\x01", {"name": "cleanreportfile1-1798426988.bin"}
        )
        self.assertEqual(report["timestamp_epoch"], 1798426988)
        self.assertIsNotNone(report["timestamp"])
        self.assertEqual(report["fields"], {"1": 150})

    def test_clean_report_readable_values(self):
        report = {
            "timestamp": "2026-12-24T01:04:01+00:00",
            "timestamp_epoch": 1798074241,
            "fields": {"1": 1798071936, "2": 38, "8": 1427},
        }
        derived = REPORT.derive_clean_report(report)
        self.assertEqual(derived["started_at"], "2026-12-24T00:25:36+00:00")
        self.assertEqual(derived["ended_at"], "2026-12-24T01:03:36+00:00")
        self.assertEqual(derived["reported_at"], "2026-12-24T01:04:01+00:00")
        self.assertEqual(derived["duration_minutes"], 38)
        self.assertEqual(derived["duration"], "38 min")
        self.assertEqual(derived["area_covered_m2"], 14.27)
        self.assertEqual(derived["area_covered_sq_ft"], 153.6)
        self.assertEqual(derived["area_covered"], "14.27 m² (154 sq ft)")
        self.assertEqual(derived["fields"], report["fields"])

    def test_clean_report_without_area_or_duration(self):
        derived = REPORT.derive_clean_report({"fields": {"1": 1798426752}})
        self.assertEqual(derived["duration_minutes"], None)
        self.assertEqual(derived["area_covered_m2"], None)
        self.assertEqual(derived["ended_at"], None)

    def test_property_aliases_and_power_mode(self):
        device = _make_device()
        device.properties_full = {
            "GET_RechargingToResume": {"value": 1},
            "GET_pad_attach_status": {"value": 1},
            "GET_Power_Mode": {"value": 0},
        }
        self.assertEqual(
            device.get_property_value("Recharging_To_Resume"), 1
        )
        self.assertEqual(device.get_property_value("MopPlateAttached"), 1)
        self.assertEqual(device.get_property_value("Power_Mode"), 1)

    def test_mop_capability_detection(self):
        old_vac = _make_device("Old")
        self.assertFalse(old_vac.supports_mop)
        mop = _make_device("2-in-1 Robot")
        self.assertTrue(mop.supports_mop)

    def test_clean_until_battery_low_alias(self):
        device = _make_device()
        device.properties_full = {"GET_CleanUntilBatteryLow": {"value": 1}}
        self.assertEqual(
            device.get_property_value("Clean_Until_Battery_Low"), 1
        )


if __name__ == "__main__":
    unittest.main()
