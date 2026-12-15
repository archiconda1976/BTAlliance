"""Alliance iTimer Pro outdoor power timer.

Decoded from the itPRO app's traffic. A frame is A5, 10 | sequence, opcode, payload length,
payload. Replies repeat the sequence and use the next opcode. Nothing is encrypted.

The timer accepts one Bluetooth connection at a time, so this connects only while it has
something to ask and lets go soon after. Phone apps keep working alongside Home Assistant.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timedelta
from typing import Any

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from . import timer_schedule

_LOGGER = logging.getLogger(__name__)

# "BX" in the advertisement, which HA reports as a little-endian company number.
MANUFACTURER_ID = 0x5842
COMMAND_UUID = "0000fff3-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000fff4-0000-1000-8000-00805f9b34fb"

UNLOCK = 0x10
POWER = 0x01
SELECT_PROGRAM = 0x24
ACTIVE_PROGRAM = 0x26
PROGRAM_LIST = 0x28
PROGRAM_NAME = 0x46
WRITE_PROGRAM = 0x30
DELETE_PROGRAM = 0x20
RENAME_PROGRAM = 0x44
CLOCK = 0x16
SUN_TIMES = 0x0D
EVENT_COUNT = 0x32
EVENT = 0x34
# Everything that has been seen on the wire. Others could do anything, so they are refused.
KNOWN_OPCODES = frozenset({UNLOCK, POWER, CLOCK, SUN_TIMES, SELECT_PROGRAM, ACTIVE_PROGRAM, PROGRAM_LIST,
                           WRITE_PROGRAM, DELETE_PROGRAM, EVENT_COUNT, EVENT, PROGRAM_NAME, RENAME_PROGRAM})

BUILT_IN_PROGRAMS = {1: "Dusk to Dawn", 2: "Dusk to Midnight"}
# Takes over when the running program is deleted. The timer always has it.
FALLBACK_PROGRAM = 2
PROGRAM_SLOTS = range(1, 11)
# The timer runs its programs by its own clock, so put it right when it drifts, as itPRO does.
CLOCK_TOLERANCE = timedelta(seconds=30)
# itPRO never asks anything straight after storing, so give the timer a moment too.
SETTLE = 0.5
POLL_INTERVAL = timedelta(minutes=5)
CONNECT_TIMEOUT = 20.0
REPLY_TIMEOUT = 1.2
ATTEMPTS = 3
IDLE_DISCONNECT = 8.0
# When to look for lights after their power comes back. They need a few seconds to start.
LIGHT_RETRY_DELAYS = (6, 12, 25)


class WrongPin(HomeAssistantError):
    """The timer refused the PIN."""


def is_power_timer(info: Any) -> bool:
    """Recognize the timer from its advertisement."""
    return MANUFACTURER_ID in (info.manufacturer_data or {})


def validate_pin(value: str) -> str:
    """The timer's PIN is six digits."""
    if len(value) != 6 or not (value.isascii() and value.isdigit()):
        raise ValueError("The PIN must be six digits")
    return value


def build_frame(sequence: int, opcode: int, payload: bytes) -> bytes:
    """Build a request."""
    return bytes([0xA5, 0x10 | (sequence & 0x0F), opcode, len(payload)]) + payload


def clock_bytes(moment: datetime) -> bytes:
    """Year, month, day, weekday from 1 for Monday, hour, minute, second, in local time."""
    return bytes([moment.year % 100, moment.month, moment.day, moment.isoweekday(),
                  moment.hour, moment.minute, moment.second])


def parse_frame(data: bytes) -> tuple[int, int, bytes] | None:
    """Return sequence, opcode and payload, or None for a damaged frame."""
    if len(data) < 4 or data[0] != 0xA5 or len(data) < 4 + data[3]:
        return None
    return data[1] & 0x0F, data[2], bytes(data[4:4 + data[3]])


class PowerTimerClient:
    """Asks the timer one thing at a time, connecting when needed."""

    def __init__(self, hass: HomeAssistant, address: str, pin: str) -> None:
        self.hass = hass
        self.address = address
        self.pin = pin
        self._client: Any = None
        self._sequence = 0
        self._lock = asyncio.Lock()
        self._pending: tuple[int, int, asyncio.Future[bytes]] | None = None
        self._cancel_idle = None

    async def async_request(self, opcode: int, payload: bytes) -> bytes:
        """Send a request and return the reply's payload."""
        if opcode not in KNOWN_OPCODES:
            raise HomeAssistantError(f"Unsupported power timer command {opcode:#04x}")
        async with self._lock:
            self._stop_idle_timer()
            try:
                await self._async_connect()
                return await self._async_exchange(opcode, payload)
            except (BleakError, TimeoutError) as err:
                await self._async_drop()
                raise HomeAssistantError(f"The power timer did not answer: {err or 'timed out'}") from err
            except WrongPin:
                await self._async_drop()
                raise
            finally:
                if self._client is not None:
                    self._cancel_idle = async_call_later(self.hass, IDLE_DISCONNECT, self._async_idle)

    async def async_close(self) -> None:
        """Let go of the timer."""
        async with self._lock:
            self._stop_idle_timer()
            await self._async_drop()

    async def _async_idle(self, _now: Any) -> None:
        self._cancel_idle = None
        # A request that slipped in first starts its own countdown.
        if not self._lock.locked():
            await self.async_close()

    def _stop_idle_timer(self) -> None:
        if self._cancel_idle is not None:
            self._cancel_idle()
            self._cancel_idle = None

    async def _async_connect(self) -> None:
        if self._client is not None and self._client.is_connected:
            return
        self._client = None
        device = bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True)
        if device is None:
            raise BleakError("it is out of Bluetooth range, or another app is connected to it")
        async with asyncio.timeout(CONNECT_TIMEOUT):
            self._client = await establish_connection(BleakClientWithServiceCache, device, self.address)
        await self._client.start_notify(NOTIFY_UUID, self._on_notification)
        reply = await self._async_exchange(UNLOCK, self.pin.encode())
        if reply[:1] != b"\x00":
            raise WrongPin("The power timer refused the PIN")

    async def _async_exchange(self, opcode: int, payload: bytes) -> bytes:
        for attempt in range(ATTEMPTS):
            self._sequence = self._sequence % 14 + 1
            future: asyncio.Future[bytes] = self.hass.loop.create_future()
            self._pending = (self._sequence, opcode + 1, future)
            try:
                await self._client.write_gatt_char(
                    COMMAND_UUID, build_frame(self._sequence, opcode, payload), response=False)
                async with asyncio.timeout(REPLY_TIMEOUT):
                    return await future
            except TimeoutError:
                _LOGGER.debug("No reply to power timer command %#04x, attempt %d", opcode, attempt + 1)
            finally:
                self._pending = None
        raise TimeoutError

    @callback
    def _on_notification(self, _sender: Any, data: bytearray) -> None:
        frame = parse_frame(bytes(data))
        # The timer also sends load readings every second.
        if frame is None or self._pending is None:
            return
        sequence, opcode, future = self._pending
        if frame[:2] == (sequence, opcode) and not future.done():
            future.set_result(frame[2])

    async def _async_drop(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            with contextlib.suppress(BleakError, TimeoutError):
                await client.disconnect()


class PowerTimerCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Keeps the power state and programs current."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: PowerTimerClient) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} power timer",
                         update_interval=POLL_INTERVAL)
        self.client = client
        self.device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name=entry.title,
            manufacturer="Alliance Outdoor Lighting", model="iTimer Pro",
            connections={("bluetooth", client.address)})

    async def _async_update_data(self) -> dict[str, Any]:
        ask = self.client.async_request
        try:
            power = await ask(POWER, bytes(3))
            active = await ask(ACTIVE_PROGRAM, bytes(1))
            details = {}
            for program in await ask(PROGRAM_LIST, bytes(1)):
                if program:
                    details[program] = await self._async_read_program(program)
            sun = await ask(SUN_TIMES, bytes(1))
            await self._async_check_clock()
        except HomeAssistantError as err:
            raise UpdateFailed(str(err)) from err
        # People can give two programs the same name, and a picker needs to tell them apart.
        names = [detail["name"] for detail in details.values()]
        programs = {key: f"{detail['name']} ({key})" if names.count(detail["name"]) > 1 else detail["name"]
                    for key, detail in details.items()}
        return {"is_on": {1: True, 2: False}.get(power[0] if power else 0),
                "active_program": active[0] if active else None, "programs": programs,
                "program_details": details,
                "sunrise": f"{sun[0]:02d}:{sun[1]:02d}" if len(sun) >= 4 else None,
                "sunset": f"{sun[2]:02d}:{sun[3]:02d}" if len(sun) >= 4 else None}

    async def _async_read_program(self, program: int) -> dict[str, Any]:
        """Read one program's name and schedule."""
        ask = self.client.async_request
        raw = await ask(PROGRAM_NAME, bytes([program]))
        stored_name = raw.split(b"\x00")[0].decode(errors="replace").strip()
        count = await ask(EVENT_COUNT, bytes([program]))
        event = await ask(EVENT, bytes([program, 1]))
        events = count[0] if count else 0
        # Program, event number, then the event.
        schedule = timer_schedule.decode(event[2:14]) if event[:1] == bytes([program]) else None
        return {"name": stored_name or BUILT_IN_PROGRAMS.get(program, f"Program {program}"),
                "stored_name": stored_name, "events": events, "schedule": schedule}

    async def _async_check_clock(self) -> None:
        """Set the timer's clock when it has drifted."""
        reply = await self.client.async_request(CLOCK, bytes(7))
        now = dt_util.now()
        try:
            clock = now.replace(year=2000 + reply[0], month=reply[1], day=reply[2],
                                hour=reply[4], minute=reply[5], second=reply[6], microsecond=0)
        except (IndexError, ValueError):
            clock = None
        if clock is not None and abs(clock - now) <= CLOCK_TOLERANCE:
            return
        _LOGGER.debug("Setting the power timer's clock, which said %s", clock)
        await self.client.async_request(CLOCK, clock_bytes(now))

    async def async_set_power(self, is_on: bool) -> None:
        """Switch the power now. The active program still acts at its next time."""
        reply = await self.client.async_request(POWER, bytes([1 if is_on else 2, 0, 0]))
        if reply[:1] != bytes([1 if is_on else 2]):
            raise HomeAssistantError("The power timer did not switch")
        self._async_patch(is_on=is_on)

    async def async_select_program(self, program: int) -> None:
        """Choose the program the timer follows."""
        if (await self.client.async_request(SELECT_PROGRAM, bytes([program])))[:1] != b"\x00":
            raise HomeAssistantError("The power timer refused the program")
        self._async_patch(active_program=program)
        # Choosing a program can switch the power straight away.
        await self.async_request_refresh()

    def program_list(self) -> list[dict[str, Any]]:
        """Every program, with its schedule when the timer's format for it is understood."""
        data = self.data or {}
        result = []
        for program, detail in (data.get("program_details") or {}).items():
            schedule = detail["schedule"] if detail["events"] == 1 else None
            result.append({
                "program": program, "name": detail["name"], "events": detail["events"],
                "built_in": program in BUILT_IN_PROGRAMS,
                "active": program == data.get("active_program"),
                "editable": program not in BUILT_IN_PROGRAMS and schedule is not None,
                "schedule": schedule})
        return result

    async def async_save_program(self, program: int | None, schedule: dict[str, Any]) -> int:
        """Store a program with one event and read it back. Returns its number."""
        await self.async_refresh()
        details = (self.data or {}).get("program_details") or {}
        if program is None:
            program = next((slot for slot in PROGRAM_SLOTS if slot not in BUILT_IN_PROGRAMS and slot not in details), None)
            if program is None:
                raise HomeAssistantError("The power timer has no room for another program")
        if program in BUILT_IN_PROGRAMS:
            raise HomeAssistantError("The timer's built-in programs can't be changed")
        if program in details and details[program]["events"] != 1:
            raise HomeAssistantError("That program has more than one event, which can't be changed here yet")
        raw = timer_schedule.encode(schedule)
        reply = await self.client.async_request(WRITE_PROGRAM, bytes([program, 1]) + raw)
        if reply[:1] != b"\x00":
            raise HomeAssistantError("The power timer refused the program")
        await asyncio.sleep(SETTLE)
        stored = await self._async_read_program(program)
        if stored["events"] != 1 or stored["schedule"] is None or timer_schedule.encode(stored["schedule"]) != raw:
            raise HomeAssistantError("The power timer didn't store the program as sent")
        # itPRO chooses a program again after changing it, so do the same for the one that's running.
        if (self.data or {}).get("active_program") == program:
            await self.client.async_request(SELECT_PROGRAM, bytes([program]))
        await self.async_request_refresh()
        return program

    async def async_delete_program(self, program: int) -> None:
        """Remove one of the person's own programs."""
        if program in BUILT_IN_PROGRAMS:
            raise HomeAssistantError("The timer's built-in programs can't be deleted")
        details = (self.data or {}).get("program_details") or {}
        # Deleting the running program hasn't been seen, so another one takes over first.
        if (self.data or {}).get("active_program") == program:
            await self.async_select_program(FALLBACK_PROGRAM)
        await self.client.async_request(DELETE_PROGRAM, bytes([program]))
        await asyncio.sleep(SETTLE)
        if program in await self.client.async_request(PROGRAM_LIST, bytes(1)):
            raise HomeAssistantError("The power timer kept the program")
        # As itPRO does, so the next program with this number starts without a name.
        if details.get(program, {}).get("stored_name"):
            with contextlib.suppress(HomeAssistantError):
                await self.client.async_request(RENAME_PROGRAM, bytes([program]) + bytes(15))
        await self.async_request_refresh()

    async def _async_find_lights(self, _now: Any) -> None:
        """Reconnect light hubs now rather than at their next poll."""
        for hub in list(self.hass.data.get(DOMAIN, {}).values()):
            if getattr(hub, "login_valid", True):
                continue
            # They failed because they had no power, which says nothing about them as gateways.
            hub.gateway_candidate_failures.clear()
            await hub.async_request_refresh()

    @callback
    def _async_patch(self, **changes: Any) -> None:
        if changes.get("is_on") and self.data is not None and self.data.get("is_on") is False:
            for delay in LIGHT_RETRY_DELAYS:
                self.config_entry.async_on_unload(async_call_later(self.hass, delay, self._async_find_lights))
        if self.data is not None:
            self.async_set_updated_data({**self.data, **changes})
