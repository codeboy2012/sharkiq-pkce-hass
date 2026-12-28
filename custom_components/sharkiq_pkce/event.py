"""Event entities for Shark IQ (PKCE) vacuums."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SHARK
from .coordinator import SharkIqConfigEntry, SharkIqUpdateCoordinator
from .helpers import as_bool
from .sharkiq_lib import Properties, SharkIqVacuum


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: SharkIqConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up cleaning event entities."""
    coordinator = config_entry.runtime_data
    devices: Iterable[SharkIqVacuum] = coordinator.shark_vacs.values()
    async_add_entities([SharkCleaningEventEntity(device, coordinator) for device in devices])


class SharkCleaningEventEntity(CoordinatorEntity[SharkIqUpdateCoordinator], EventEntity):
    """Event when a clean finishes or the robot reports an error."""

    _attr_has_entity_name = True
    _attr_name = "Cleaning event"
    _attr_icon = "mdi:bell-ring-outline"
    _attr_event_types = ["clean_complete", "error"]

    def __init__(
        self, sharkiq: SharkIqVacuum, coordinator: SharkIqUpdateCoordinator
    ) -> None:
        super().__init__(coordinator)
        self.sharkiq = sharkiq
        self._attr_unique_id = f"{sharkiq.serial_number}_cleaning_event"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, sharkiq.serial_number)},
            manufacturer=SHARK,
            model=sharkiq.vac_model_number or sharkiq.oem_model_number,
            name=sharkiq.name,
            serial_number=sharkiq.serial_number,
            sw_version=sharkiq.get_property_value(Properties.ROBOT_FIRMWARE_VERSION),
        )
        self._last_completed = self._is_completed()
        self._last_error = sharkiq.error_code

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success and self.coordinator.device_is_online(
            self.sharkiq.serial_number
        )

    def _is_completed(self) -> bool:
        return bool(
            as_bool(self.sharkiq.get_property_value("MissionComplete"))
            or as_bool(self.sharkiq.get_property_value("CleanComplete"))
        )

    def _handle_coordinator_update(self) -> None:
        super()._handle_coordinator_update()
        completed = self._is_completed()
        error_code = self.sharkiq.error_code
        changed = False
        if completed and self._last_completed is False:
            self._trigger_event(
                "clean_complete",
                {
                    "mission_complete": as_bool(
                        self.sharkiq.get_property_value("MissionComplete")
                    ),
                    "clean_complete": as_bool(
                        self.sharkiq.get_property_value("CleanComplete")
                    ),
                },
            )
            changed = True
        if error_code and error_code != self._last_error:
            self._trigger_event(
                "error",
                {
                    "error_code": error_code,
                    "error_message": self.sharkiq.error_text,
                },
            )
            changed = True
        self._last_completed = completed
        self._last_error = error_code
        if changed:
            self.async_write_ha_state()
