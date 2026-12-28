"""Binary sensors for Shark IQ (PKCE) vacuums."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SHARK
from .coordinator import SharkIqConfigEntry, SharkIqUpdateCoordinator
from .helpers import supports_mop
from .sharkiq_lib import Properties, SharkIqVacuum

TRUTHY_STRINGS = {"1", "true", "on", "yes", "charging", "docked", "active", "online"}


def _as_bool(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in TRUTHY_STRINGS
    try:
        return bool(int(value))
    except (TypeError, ValueError):
        return bool(value)


def _property_bool(prop: Properties | str) -> Callable[[SharkIqVacuum], bool | None]:
    return lambda device: _as_bool(device.get_property_value(prop))


def _reported(device: SharkIqVacuum, prop_name: str) -> bool:
    """Return True when the device has a non-empty value for a property."""
    value = device.get_property_value(prop_name)
    return value is not None and value != ""


def _is_online(device: SharkIqVacuum, coordinator: SharkIqUpdateCoordinator) -> bool:
    return coordinator.device_is_online(device.serial_number)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: SharkIqConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Shark IQ binary sensors for a config entry."""
    coordinator = config_entry.runtime_data
    devices: Iterable[SharkIqVacuum] = coordinator.shark_vacs.values()
    entities: list[BinarySensorEntity] = []
    for device in devices:
        entities.extend(
            SharkBinarySensor(device, coordinator, spec)
            for spec in BINARY_SENSOR_SPECS
        )
        for prop_name, spec, needs_mop in OPTIONAL_BINARY_SENSOR_SPECS:
            if needs_mop and not supports_mop(device):
                continue
            if _reported(device, prop_name):
                entities.append(SharkBinarySensor(device, coordinator, spec))
        entities.append(SharkOnlineBinarySensor(device, coordinator))
    async_add_entities(entities)


class SharkBinarySensor(CoordinatorEntity[SharkIqUpdateCoordinator], BinarySensorEntity):
    """Binary sensor backed by one Shark device property."""

    _attr_has_entity_name = True

    def __init__(
        self,
        sharkiq: SharkIqVacuum,
        coordinator: SharkIqUpdateCoordinator,
        spec: tuple[str, str, str, Callable[[SharkIqVacuum], Any], Any, Any],
    ) -> None:
        """Create a binary sensor."""
        super().__init__(coordinator)
        self.sharkiq = sharkiq
        key, name, icon, value_fn, device_class, entity_category = spec
        self._value_fn = value_fn
        self._attr_unique_id = f"{sharkiq.serial_number}_{key}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_device_class = device_class
        self._attr_entity_category = entity_category
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, sharkiq.serial_number)},
            manufacturer=SHARK,
            model=sharkiq.vac_model_number or sharkiq.oem_model_number,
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
    def is_on(self) -> bool | None:
        """Return the binary value."""
        return _as_bool(self._value_fn(self.sharkiq))


class SharkOnlineBinarySensor(CoordinatorEntity[SharkIqUpdateCoordinator], BinarySensorEntity):
    """Connectivity sensor for a Shark vacuum."""

    _attr_has_entity_name = True
    _attr_name = "Online"
    _attr_icon = "mdi:cloud-check-outline"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, sharkiq: SharkIqVacuum, coordinator: SharkIqUpdateCoordinator
    ) -> None:
        """Create a connectivity sensor."""
        super().__init__(coordinator)
        self.sharkiq = sharkiq
        self._attr_unique_id = f"{sharkiq.serial_number}_online"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, sharkiq.serial_number)},
            manufacturer=SHARK,
            model=sharkiq.vac_model_number or sharkiq.oem_model_number,
            name=sharkiq.name,
            serial_number=sharkiq.serial_number,
            sw_version=sharkiq.get_property_value(Properties.ROBOT_FIRMWARE_VERSION),
        )

    @property
    def available(self) -> bool:
        """Return True if the last update succeeded."""
        return bool(self.coordinator.last_update_success)

    @property
    def is_on(self) -> bool:
        """Return True if the vacuum is online."""
        return _is_online(self.sharkiq, self.coordinator)


BINARY_SENSOR_SPECS: tuple[tuple[str, str, str, Callable[[SharkIqVacuum], Any], Any, Any], ...] = (
    (
        "charging",
        "Charging",
        "mdi:battery-charging",
        _property_bool(Properties.CHARGING_STATUS),
        BinarySensorDeviceClass.BATTERY_CHARGING,
        None,
    ),
    (
        "docked",
        "Docked",
        "mdi:home-battery-outline",
        _property_bool(Properties.DOCKED_STATUS),
        None,
        None,
    ),
    (
        "low_light_mission",
        "Low light mission",
        "mdi:brightness-3",
        _property_bool(Properties.LOW_LIGHT_MISSION),
        None,
        EntityCategory.DIAGNOSTIC,
    ),
    (
        "clean_complete",
        "Clean complete",
        "mdi:check-circle-outline",
        _property_bool(Properties.CLEAN_COMPLETE),
        None,
        None,
    ),
    (
        "evacuating",
        "Evacuating",
        "mdi:delete-sweep-outline",
        _property_bool(Properties.EVACUATING),
        None,
        None,
    ),
)

OPTIONAL_BINARY_SENSOR_SPECS: tuple[
    tuple[
        str,
        tuple[str, str, str, Callable[[SharkIqVacuum], Any], Any, Any],
        bool,
    ],
    ...
] = (
    (
        "GET_CleanUntilBatteryLow",
        (
            "clean_until_battery_low",
            "Clean until battery low",
            "mdi:battery-alert",
            _property_bool("GET_CleanUntilBatteryLow"),
            None,
            None,
        ),
        False,
    ),
    (
        Properties.RECHARGING_TO_RESUME.value,
        (
            "recharging_to_resume",
            "Recharging to resume",
            "mdi:battery-clock-outline",
            _property_bool(Properties.RECHARGING_TO_RESUME),
            None,
            None,
        ),
        False,
    ),
    (
        "MissionComplete",
        (
            "mission_complete",
            "Mission complete",
            "mdi:flag-checkered",
            _property_bool("MissionComplete"),
            None,
            None,
        ),
        False,
    ),
    (
        "MopPlateAttached",
        (
            "mop_plate_attached",
            "Mop pad attached",
            "mdi:water-outline",
            _property_bool("MopPlateAttached"),
            None,
            None,
        ),
        True,
    ),
    (
        "WaterTankInstalled",
        (
            "water_tank_installed",
            "Water tank attached",
            "mdi:water-pump",
            _property_bool("WaterTankInstalled"),
            None,
            None,
        ),
        True,
    ),
    (
        "Water_Tank_Empty",
        (
            "water_tank_empty",
            "Water tank empty",
            "mdi:water-alert",
            _property_bool("Water_Tank_Empty"),
            None,
            None,
        ),
        True,
    ),
)
