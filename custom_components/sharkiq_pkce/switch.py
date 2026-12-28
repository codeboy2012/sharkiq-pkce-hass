"""Switch entities for Shark IQ (PKCE) vacuums."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SHARK
from .coordinator import SharkIqConfigEntry, SharkIqUpdateCoordinator
from .helpers import property_reported
from .pending import PendingValue
from .sharkiq_lib import Properties, SharkIqVacuum


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "on", "yes", "active"}
    return bool(value)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: SharkIqConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Shark IQ switches for a config entry."""
    coordinator = config_entry.runtime_data
    devices: Iterable[SharkIqVacuum] = coordinator.shark_vacs.values()
    entities: list[SwitchEntity] = []
    for device in devices:
        entities.append(SharkRechargeResumeSwitch(device, coordinator))
        for spec in OPTIONAL_SWITCH_SPECS:
            if property_reported(device, spec[0]):
                entities.append(SharkOptionalSwitch(device, coordinator, spec))
    async_add_entities(entities)


class SharkRechargeResumeSwitch(CoordinatorEntity[SharkIqUpdateCoordinator], SwitchEntity):
    """Recharge and resume setting for a Shark vacuum."""

    _attr_has_entity_name = True
    _attr_name = "Recharge and resume (Extended clean)"
    _attr_icon = "mdi:battery-sync-outline"

    def __init__(
        self, sharkiq: SharkIqVacuum, coordinator: SharkIqUpdateCoordinator
    ) -> None:
        """Create a recharge and resume switch."""
        super().__init__(coordinator)
        self.sharkiq = sharkiq
        self._pending = PendingValue()
        self._attr_unique_id = f"{sharkiq.serial_number}_recharge_resume"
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
    def is_on(self) -> bool:
        """Return whether recharge and resume is enabled."""
        pending = self._pending.value
        if pending is not None:
            return _truthy(pending)
        return _truthy(self.sharkiq.get_property_value(Properties.RECHARGE_RESUME))

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable recharge and resume."""
        await self.sharkiq.async_set_property_value(Properties.RECHARGE_RESUME, True)
        self._pending.set(True)
        await self.coordinator.async_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable recharge and resume."""
        await self.sharkiq.async_set_property_value(Properties.RECHARGE_RESUME, False)
        self._pending.set(False)
        await self.coordinator.async_refresh()

    def _handle_coordinator_update(self) -> None:
        self._pending.clear_if_matches(
            self.sharkiq.get_property_value(Properties.RECHARGE_RESUME)
        )
        super()._handle_coordinator_update()


class SharkOptionalSwitch(CoordinatorEntity[SharkIqUpdateCoordinator], SwitchEntity):
    """Optional boolean setting for a Shark vacuum."""

    _attr_has_entity_name = True

    def __init__(
        self,
        sharkiq: SharkIqVacuum,
        coordinator: SharkIqUpdateCoordinator,
        spec: tuple[str, str, str, Any, Any],
    ) -> None:
        super().__init__(coordinator)
        self.sharkiq = sharkiq
        prop_name, name, icon, on_value, off_value = spec
        self._prop_name = prop_name
        self._on_value = on_value
        self._off_value = off_value
        self._pending = PendingValue()
        self._attr_unique_id = f"{sharkiq.serial_number}_{prop_name.lower()}"
        self._attr_name = name
        self._attr_icon = icon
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
    def is_on(self) -> bool:
        pending = self._pending.value
        if pending is not None:
            return _truthy(pending)
        return _truthy(self.sharkiq.get_property_value(self._prop_name))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.sharkiq.async_set_property_value(
            self._prop_name, self._on_value
        )
        self._pending.set(self._on_value)
        await self.coordinator.async_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.sharkiq.async_set_property_value(
            self._prop_name, self._off_value
        )
        self._pending.set(self._off_value)
        await self.coordinator.async_refresh()

    def _handle_coordinator_update(self) -> None:
        self._pending.clear_if_matches(
            self.sharkiq.get_property_value(self._prop_name)
        )
        super()._handle_coordinator_update()


OPTIONAL_SWITCH_SPECS: tuple[tuple[str, str, str, Any, Any], ...] = (
    ("LowLightMission", "Low light mission", "mdi:brightness-3", True, False),
    (
        "CleanUntilBatteryLow",
        "Clean until battery low",
        "mdi:battery-alert",
        True,
        False,
    ),
    ("button_sounds", "Button sounds", "mdi:volume-high", 1, 0),
    (
        "room_by_room_clean",
        "Room-by-room clean",
        "mdi:floor-plan",
        True,
        False,
    ),
)
