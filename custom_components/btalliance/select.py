"""Program picker for the iTimer Pro."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .power_timer import PowerTimerCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    """Set up the program picker."""
    async_add_entities([PowerTimerProgram(hass.data[DOMAIN][entry.entry_id], entry.entry_id)])


class PowerTimerProgram(CoordinatorEntity[PowerTimerCoordinator], SelectEntity):
    """The stored program the timer follows."""

    _attr_has_entity_name = True
    _attr_name = "Program"
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, coordinator: PowerTimerCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_program"
        self._attr_device_info = coordinator.device_info

    @property
    def _programs(self) -> dict[int, str]:
        return (self.coordinator.data or {}).get("programs", {})

    @property
    def options(self) -> list[str]:
        """Return the stored programs."""
        return list(self._programs.values())

    @property
    def current_option(self) -> str | None:
        """Return the active program."""
        return self._programs.get((self.coordinator.data or {}).get("active_program"))

    async def async_select_option(self, option: str) -> None:
        """Change the active program."""
        program = next(key for key, name in self._programs.items() if name == option)
        await self.coordinator.async_select_program(program)
