"""Sensors for Shark IQ (PKCE) vacuums."""

from __future__ import annotations

from collections.abc import Callable, Iterable
import json
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, SIGNAL_STRENGTH_DECIBELS_MILLIWATT
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SHARK
from .coordinator import SharkIqConfigEntry, SharkIqUpdateCoordinator
from .sharkiq_lib import OperatingModes, Properties, SharkIqVacuum

OPERATING_MODE_NAMES = {
    OperatingModes.STOP: "Stopped",
    OperatingModes.PAUSE: "Paused",
    OperatingModes.START: "Cleaning",
    OperatingModes.RETURN: "Returning",
    OperatingModes.EXPLORE: "Exploring",
    OperatingModes.MOP: "Mopping",
    OperatingModes.VACCUM_AND_MOP: "Vacuum and mopping",
}


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _mode_name(value: Any) -> str | None:
    if value is None:
        return None
    code = _as_int(value)
    if code is None:
        return str(value)
    return OPERATING_MODE_NAMES.get(code, str(code))


def _property(device: SharkIqVacuum, prop: Properties) -> Any:
    return device.get_property_value(prop)


def _model(device: SharkIqVacuum) -> str | None:
    return device.vac_model_number or device.oem_model_number or None


def _cleaning_statistics(device: SharkIqVacuum) -> str | None:
    value = _property(device, Properties.CLEANING_STATISTICS)
    if value is None:
        return None
    text = str(value)
    return text[:255]


def _reported(device: SharkIqVacuum, prop_name: str) -> bool:
    """Return True when the device has a non-empty value for a property."""
    value = device.get_property_value(prop_name)
    return value is not None and value != ""


def _raw_text(prop_name: str) -> Callable[[SharkIqVacuum], str | None]:
    """Return a safe text value for an arbitrary device property."""

    def _value(device: SharkIqVacuum) -> str | None:
        value = device.get_property_value(prop_name)
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            return "On" if value else "Off"
        if isinstance(value, (dict, list)):
            value = json.dumps(value, separators=(",", ":"))
        return str(value)[:255]

    return _value


def _warning_text(device: SharkIqVacuum) -> str | None:
    """Return the robot warning text."""
    value = device.get_property_value("GET_warning")
    if value is None or value == "":
        return None
    if value in (0, "0"):
        return "No warning"
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"))[:255]
    return str(value)[:255]


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: SharkIqConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Shark IQ sensors for a config entry."""
    coordinator = config_entry.runtime_data
    devices: Iterable[SharkIqVacuum] = coordinator.shark_vacs.values()
    entities: list[SensorEntity] = []
    for device in devices:
        entities.append(SharkBatterySensor(device, coordinator))
        entities.extend(SharkPropertySensor(device, coordinator, spec) for spec in SENSOR_SPECS)
        entities.extend(
            SharkPropertySensor(device, coordinator, spec)
            for prop_name, spec in OPTIONAL_SENSOR_SPECS
            if _reported(device, prop_name)
        )
    async_add_entities(entities)


class SharkBatterySensor(CoordinatorEntity[SharkIqUpdateCoordinator], SensorEntity):
    """Shark IQ battery level sensor."""

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_has_entity_name = True
    _attr_name = "Battery"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, sharkiq: SharkIqVacuum, coordinator: SharkIqUpdateCoordinator
    ) -> None:
        """Create a new SharkBatterySensor."""
        super().__init__(coordinator)
        self.sharkiq = sharkiq
        self._attr_unique_id = f"{sharkiq.serial_number}_battery"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, sharkiq.serial_number)},
            manufacturer=SHARK,
            model=_model(sharkiq),
            name=sharkiq.name,
            serial_number=sharkiq.serial_number,
            sw_version=sharkiq.get_property_value(Properties.ROBOT_FIRMWARE_VERSION),
        )

    @property
    def available(self) -> bool:
        """Return True if the last update succeeded and the vacuum is online."""
        return self.coordinator.last_update_success and self.coordinator.device_is_online(
            self.sharkiq.serial_number
        )

    @property
    def native_value(self) -> int | None:
        """Return the current battery level."""
        return _as_int(self.sharkiq.get_property_value(Properties.BATTERY_CAPACITY))


class SharkPropertySensor(CoordinatorEntity[SharkIqUpdateCoordinator], SensorEntity):
    """Sensor backed by one Shark device property."""

    def __init__(
        self,
        sharkiq: SharkIqVacuum,
        coordinator: SharkIqUpdateCoordinator,
        spec: tuple[str, str, str, Callable[[SharkIqVacuum], Any], Any, Any, Any, Any, bool],
    ) -> None:
        """Create a property sensor."""
        super().__init__(coordinator)
        self.sharkiq = sharkiq
        key, name, icon, value_fn, device_class, unit, state_class, entity_category, enabled = spec
        self._value_fn = value_fn
        self._attr_unique_id = f"{sharkiq.serial_number}_{key}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_state_class = state_class
        self._attr_entity_category = entity_category
        self._attr_entity_registry_enabled_default = enabled
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, sharkiq.serial_number)},
            manufacturer=SHARK,
            model=_model(sharkiq),
            name=sharkiq.name,
            serial_number=sharkiq.serial_number,
            sw_version=sharkiq.get_property_value(Properties.ROBOT_FIRMWARE_VERSION),
        )

    @property
    def available(self) -> bool:
        """Return True if the last update succeeded and the vacuum is online."""
        return self.coordinator.last_update_success and self.coordinator.device_is_online(
            self.sharkiq.serial_number
        )

    @property
    def native_value(self) -> Any:
        """Return the current property value."""
        return self._value_fn(self.sharkiq)


SENSOR_SPECS: tuple[tuple[str, str, str, Callable[[SharkIqVacuum], Any], Any, Any, Any, Any, bool], ...] = (
    (
        "operating_mode",
        "Operating mode",
        "mdi:robot-vacuum",
        lambda d: _mode_name(_property(d, Properties.OPERATING_MODE)),
        None,
        None,
        None,
        None,
        True,
    ),
    (
        "error_code",
        "Error code",
        "mdi:alert-circle-outline",
        lambda d: _as_int(_property(d, Properties.ERROR_CODE)),
        None,
        None,
        None,
        EntityCategory.DIAGNOSTIC,
        True,
    ),
    (
        "error_message",
        "Error message",
        "mdi:alert-circle-outline",
        lambda d: d.error_text,
        None,
        None,
        None,
        EntityCategory.DIAGNOSTIC,
        True,
    ),
    (
        "wifi_signal",
        "Wi-Fi signal",
        "mdi:wifi",
        lambda d: _as_int(_property(d, Properties.RSSI)),
        SensorDeviceClass.SIGNAL_STRENGTH,
        SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        SensorStateClass.MEASUREMENT,
        EntityCategory.DIAGNOSTIC,
        True,
    ),
    (
        "firmware_version",
        "Firmware version",
        "mdi:chip",
        lambda d: _property(d, Properties.ROBOT_FIRMWARE_VERSION),
        None,
        None,
        None,
        EntityCategory.DIAGNOSTIC,
        True,
    ),
    (
        "model",
        "Model",
        "mdi:information-outline",
        _model,
        None,
        None,
        None,
        EntityCategory.DIAGNOSTIC,
        True,
    ),
    (
        "serial_number",
        "Serial number",
        "mdi:barcode",
        lambda d: d.serial_number,
        None,
        None,
        None,
        EntityCategory.DIAGNOSTIC,
        True,
    ),
    (
        "nav_module_firmware",
        "Navigation firmware",
        "mdi:chip",
        lambda d: _property(d, Properties.NAV_MODULE_FW_VERSION),
        None,
        None,
        None,
        EntityCategory.DIAGNOSTIC,
        True,
    ),
    (
        "cleaning_statistics",
        "Cleaning statistics",
        "mdi:chart-bar",
        _cleaning_statistics,
        None,
        None,
        None,
        EntityCategory.DIAGNOSTIC,
        False,
    ),
)

OPTIONAL_SENSOR_SPECS: tuple[
    tuple[str, tuple[str, str, str, Callable[[SharkIqVacuum], Any], Any, Any, Any, Any, bool]], ...
] = (
    (
        "GET_warning",
        (
            "warning",
            "Warning",
            "mdi:alert-outline",
            _warning_text,
            None,
            None,
            None,
            EntityCategory.DIAGNOSTIC,
            True,
        ),
    ),
    (
        "GET_robot_status",
        (
            "robot_status",
            "Robot status",
            "mdi:robot-vacuum-variant",
            _raw_text("GET_robot_status"),
            None,
            None,
            None,
            EntityCategory.DIAGNOSTIC,
            True,
        ),
    ),
    (
        "GET_CleanRatio",
        (
            "clean_ratio",
            "Clean ratio",
            "mdi:percent-outline",
            _raw_text("GET_CleanRatio"),
            None,
            None,
            None,
            EntityCategory.DIAGNOSTIC,
            True,
        ),
    ),
    (
        "GET_recharge_resume_status",
        (
            "recharge_resume_status",
            "Recharge and resume status",
            "mdi:battery-sync-outline",
            _raw_text("GET_recharge_resume_status"),
            None,
            None,
            None,
            EntityCategory.DIAGNOSTIC,
            True,
        ),
    ),
    (
        "GET_rssi_status",
        (
            "rssi_status",
            "Wi-Fi status",
            "mdi:wifi-check",
            _raw_text("GET_rssi_status"),
            None,
            None,
            None,
            EntityCategory.DIAGNOSTIC,
            True,
        ),
    ),
    (
        "GET_CRCount",
        (
            "cr_count",
            "Cleaning run count",
            "mdi:counter",
            _raw_text("GET_CRCount"),
            None,
            None,
            None,
            EntityCategory.DIAGNOSTIC,
            True,
        ),
    ),
    (
        "GET_suction_power",
        (
            "suction_power",
            "Suction power",
            "mdi:fan",
            _raw_text("GET_suction_power"),
            None,
            None,
            None,
            EntityCategory.DIAGNOSTIC,
            True,
        ),
    ),
    (
        "GET_total_statistics",
        (
            "total_statistics",
            "Total statistics",
            "mdi:chart-box-outline",
            _raw_text("GET_total_statistics"),
            None,
            None,
            None,
            EntityCategory.DIAGNOSTIC,
            False,
        ),
    ),
    (
        "GET_CleanRatioDetails",
        (
            "clean_ratio_details",
            "Clean ratio details",
            "mdi:chart-bar-stacked",
            _raw_text("GET_CleanRatioDetails"),
            None,
            None,
            None,
            EntityCategory.DIAGNOSTIC,
            False,
        ),
    ),
)
