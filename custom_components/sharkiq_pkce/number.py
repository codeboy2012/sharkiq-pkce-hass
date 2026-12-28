"""Number entities for Shark IQ (PKCE) vacuums."""

from __future__ import annotations

from collections.abc import Iterable

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SHARK
from .coordinator import SharkIqConfigEntry, SharkIqUpdateCoordinator
from .helpers import property_reported
from .sharkiq_lib import Properties, SharkIqVacuum

VOLUME_PROPERTY = "Robot_Volume_Setting"


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: SharkIqConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up volume controls for Shark vacuums that report volume."""
    coordinator = config_entry.runtime_data
    devices: Iterable[SharkIqVacuum] = coordinator.shark_vacs.values()
    async_add_entities(
        [
            SharkVolumeNumber(device, coordinator)
            for device in devices
            if property_reported(device, VOLUME_PROPERTY)
        ]
    )


class SharkVolumeNumber(CoordinatorEntity[SharkIqUpdateCoordinator], NumberEntity):
    """Robot volume control from 0 to 100 percent."""

    _attr_has_entity_name = True
    _attr_name = "Volume"
    _attr_icon = "mdi:volume-high"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(
        self, sharkiq: SharkIqVacuum, coordinator: SharkIqUpdateCoordinator
    ) -> None:
        super().__init__(coordinator)
        self.sharkiq = sharkiq
        self._attr_unique_id = f"{sharkiq.serial_number}_volume"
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
        return self.coordinator.last_update_success and self.coordinator.device_is_online(
            self.sharkiq.serial_number
        )

    @property
    def native_value(self) -> float | None:
        value = self.sharkiq.get_property_value(VOLUME_PROPERTY)
        if value is None or value == "":
            return None
        try:
            volume = int(float(value))
        except (TypeError, ValueError):
            return None
        return float(max(0, min(100, volume)))

    async def async_set_native_value(self, value: float) -> None:
        volume = int(round(max(0.0, min(100.0, value))))
        await self.sharkiq.async_set_property_value(VOLUME_PROPERTY, volume)
        await self.coordinator.async_refresh()
