"""Buttons for Shark IQ (PKCE) vacuums."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable

from homeassistant.components.button import ButtonEntity
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SHARK
from .coordinator import SharkIqConfigEntry, SharkIqUpdateCoordinator
from .sharkiq_lib import OperatingModes, Properties, SharkIqVacuum


async def _start(device: SharkIqVacuum) -> None:
    await device.async_set_operating_mode(OperatingModes.START)


async def _pause(device: SharkIqVacuum) -> None:
    await device.async_set_operating_mode(OperatingModes.PAUSE)


async def _stop(device: SharkIqVacuum) -> None:
    await device.async_set_operating_mode(OperatingModes.STOP)


async def _dock(device: SharkIqVacuum) -> None:
    await device.async_set_operating_mode(OperatingModes.RETURN)


async def _find(device: SharkIqVacuum) -> None:
    await device.async_find_device()


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: SharkIqConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Shark IQ buttons for a config entry."""
    coordinator = config_entry.runtime_data
    devices: Iterable[SharkIqVacuum] = coordinator.shark_vacs.values()
    entities: list[ButtonEntity] = []
    for device in devices:
        entities.extend(
            SharkActionButton(device, coordinator, spec) for spec in BUTTON_SPECS
        )
    async_add_entities(entities)


class SharkActionButton(CoordinatorEntity[SharkIqUpdateCoordinator], ButtonEntity):
    """Action button for a Shark vacuum."""

    _attr_has_entity_name = True

    def __init__(
        self,
        sharkiq: SharkIqVacuum,
        coordinator: SharkIqUpdateCoordinator,
        spec: tuple[str, str, str, Callable[[SharkIqVacuum], Awaitable[None]]],
    ) -> None:
        """Create an action button."""
        super().__init__(coordinator)
        self.sharkiq = sharkiq
        key, name, icon, action = spec
        self._action = action
        self._attr_unique_id = f"{sharkiq.serial_number}_button_{key}"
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
        """Return True if the last update succeeded and the vacuum is online."""
        return self.coordinator.last_update_success and self.coordinator.device_is_online(
            self.sharkiq.serial_number
        )

    async def async_press(self) -> None:
        """Run the button action."""
        await self._action(self.sharkiq)
        await self.coordinator.async_refresh()


BUTTON_SPECS: tuple[tuple[str, str, str, Callable[[SharkIqVacuum], Awaitable[None]]], ...] = (
    ("start", "Start cleaning", "mdi:play", _start),
    ("pause", "Pause", "mdi:pause", _pause),
    ("stop", "Stop", "mdi:stop", _stop),
    ("dock", "Return to dock", "mdi:home-import-outline", _dock),
    ("find", "Find robot", "mdi:map-marker-radius", _find),
)
