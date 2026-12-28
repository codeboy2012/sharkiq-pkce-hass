"""Select entities for Shark IQ (PKCE) vacuums."""

from __future__ import annotations

from collections.abc import Iterable

from homeassistant.components.select import SelectEntity
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SHARK
from .coordinator import SharkIqConfigEntry, SharkIqUpdateCoordinator
from .helpers import property_reported, supports_mop
from .pending import PendingValue
from .sharkiq_lib import PowerModes, Properties, SharkIqVacuum

FAN_SPEEDS_MAP = {
    "Eco": PowerModes.ECO,
    "Normal": PowerModes.NORMAL,
    "Max": PowerModes.MAX,
}
FAN_SPEEDS_REVERSE = {v: k for k, v in FAN_SPEEDS_MAP.items()}
FLOW_MODES_MAP = {"Off": 0, "Low": 1, "Medium": 2, "High": 3}
FLOW_MODES_REVERSE = {v: k for k, v in FLOW_MODES_MAP.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: SharkIqConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Shark IQ selects for a config entry."""
    coordinator = config_entry.runtime_data
    devices: Iterable[SharkIqVacuum] = coordinator.shark_vacs.values()
    entities: list[SelectEntity] = []
    for device in devices:
        entities.append(SharkFanSpeedSelect(device, coordinator))
        if supports_mop(device) and (
            property_reported(device, "Flow_Mode")
            or property_reported(device, "Default_Flow_Mode")
        ):
            entities.append(SharkFlowModeSelect(device, coordinator))
    async_add_entities(entities)


class SharkFanSpeedSelect(CoordinatorEntity[SharkIqUpdateCoordinator], SelectEntity):
    """Fan speed selector for a Shark vacuum."""

    _attr_has_entity_name = True
    _attr_name = "Fan speed"
    _attr_icon = "mdi:fan"
    _attr_options = list(FAN_SPEEDS_MAP)

    def __init__(
        self, sharkiq: SharkIqVacuum, coordinator: SharkIqUpdateCoordinator
    ) -> None:
        """Create a fan speed select entity."""
        super().__init__(coordinator)
        self.sharkiq = sharkiq
        self._pending = PendingValue()
        self._attr_unique_id = f"{sharkiq.serial_number}_fan_speed"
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

    def _reported_option(self) -> str | None:
        value = self.sharkiq.get_property_value(Properties.POWER_MODE)
        try:
            return FAN_SPEEDS_REVERSE.get(PowerModes(int(value)))
        except (TypeError, ValueError):
            return FAN_SPEEDS_REVERSE.get(value)

    @property
    def current_option(self) -> str | None:
        """Return the current fan speed."""
        pending = self._pending.value
        if pending is not None:
            return pending
        return self._reported_option()

    async def async_select_option(self, option: str) -> None:
        """Set the fan speed."""
        await self.sharkiq.async_set_property_value(
            Properties.POWER_MODE, FAN_SPEEDS_MAP[option]
        )
        self._pending.set(option)
        await self.coordinator.async_refresh()

    def _handle_coordinator_update(self) -> None:
        self._pending.clear_if_matches(self._reported_option())
        super()._handle_coordinator_update()


class SharkFlowModeSelect(CoordinatorEntity[SharkIqUpdateCoordinator], SelectEntity):
    """Water flow selector for Shark mop models."""

    _attr_has_entity_name = True
    _attr_name = "Water flow"
    _attr_icon = "mdi:water-opacity"
    _attr_options = list(FLOW_MODES_MAP)

    def __init__(
        self, sharkiq: SharkIqVacuum, coordinator: SharkIqUpdateCoordinator
    ) -> None:
        super().__init__(coordinator)
        self.sharkiq = sharkiq
        self._pending = PendingValue()
        self._attr_unique_id = f"{sharkiq.serial_number}_flow_mode"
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

    def _reported_option(self) -> str | None:
        value = self.sharkiq.get_property_value("Flow_Mode")
        if value is None or value == "":
            value = self.sharkiq.get_property_value("Default_Flow_Mode")
        if isinstance(value, str):
            text = value.strip()
            if text.isdigit():
                return FLOW_MODES_REVERSE.get(int(text))
            for option in FLOW_MODES_MAP:
                if option.lower() == text.lower():
                    return option
            return None
        try:
            return FLOW_MODES_REVERSE.get(int(value))
        except (TypeError, ValueError):
            return None

    @property
    def current_option(self) -> str | None:
        pending = self._pending.value
        if pending is not None:
            return pending
        return self._reported_option()

    async def async_select_option(self, option: str) -> None:
        await self.sharkiq.async_set_property_value("Flow_Mode", FLOW_MODES_MAP[option])
        self._pending.set(option)
        await self.coordinator.async_refresh()

    def _handle_coordinator_update(self) -> None:
        self._pending.clear_if_matches(self._reported_option())
        super()._handle_coordinator_update()
