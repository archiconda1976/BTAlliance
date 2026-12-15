"""Power switch for the iTimer Pro."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .power_timer import PowerTimerCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    """Set up the power switch."""
    async_add_entities([PowerTimerSwitch(hass.data[DOMAIN][entry.entry_id], entry.entry_id)])


class PowerTimerSwitch(CoordinatorEntity[PowerTimerCoordinator], SwitchEntity):
    """Switches everything plugged into the timer."""

    _attr_has_entity_name = True
    _attr_name = "Power"
    _attr_device_class = SwitchDeviceClass.OUTLET

    def __init__(self, coordinator: PowerTimerCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_power"
        self._attr_device_info = coordinator.device_info

    @property
    def is_on(self) -> bool | None:
        """Return whether the power is on."""
        return (self.coordinator.data or {}).get("is_on")

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the power on."""
        await self.coordinator.async_set_power(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the power off."""
        await self.coordinator.async_set_power(False)
