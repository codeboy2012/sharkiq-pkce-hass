"""Buttons for Shark IQ (PKCE) vacuums."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable

from homeassistant.components.button import ButtonEntity
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SHARK
from .coordinator import SharkIqConfigEntry, SharkIqUpdateCoordinator
from .helpers import supports_explore, supports_mop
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


async def _explore(device: SharkIqVacuum) -> None:
    await device.async_set_operating_mode(OperatingModes.EXPLORE)


async def _mop(device: SharkIqVacuum) -> None:
    await device.async_set_operating_mode(OperatingModes.MOP)


async def _vacuum_and_mop(device: SharkIqVacuum) -> None:
    await device.async_set_operating_mode(OperatingModes.VACCUM_AND_MOP)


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
        if supports_explore(device):
            entities.append(
                SharkActionButton(
                    device,
                    coordinator,
                    ("explore", "Explore", "mdi:map-search-outline", _explore),
                )
            )
        if supports_mop(device):
            entities.extend(
                SharkActionButton(device, coordinator, spec)
                for spec in MOP_BUTTON_SPECS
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

MOP_BUTTON_SPECS: tuple[tuple[str, str, str, Callable[[SharkIqVacuum], Awaitable[None]]], ...] = (
    ("mop", "Mop", "mdi:water-outline", _mop),
    ("vacuum_and_mop", "Vacuum and mop", "mdi:water-plus-outline", _vacuum_and_mop),
)
