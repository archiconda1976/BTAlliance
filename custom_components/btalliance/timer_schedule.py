"""The iTimer Pro's program format, decoded from the itPRO app's traffic.

A program holds events. Only programs with one event have been seen being written, so those are
the only ones this can change. An event is two edges of six bytes, on then off:

- A time edge is ``01, days, hour, minute, 0, is_on``. The first byte's top bit is set when itPRO
  worked out the off time from a duration.
- A sun edge is ``02`` (sunrise) or ``03`` (sunset), then ``days, is_on, 0, 0, minutes_before``.

Days are bits from Monday. For an event that runs past midnight, itPRO also gives the off edge
the following days.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TURN_ON = ("time", "sunset", "sunrise")
TURN_OFF = ("time", "sunrise", "duration")
# Only a 15-minute sun offset has been seen, so stay inside what fits in one byte of minutes.
MAX_OFFSET = 59
MINUTES_PER_DAY = 1440


def _minutes(value: str) -> int:
    """Read "HH:MM" as minutes after midnight."""
    try:
        hours, minutes = (int(part) for part in str(value).split(":")[:2])
    except ValueError as err:
        raise vol.Invalid(f"Expected a time like 18:30, got {value!r}") from err
    if not (0 <= hours < 24 and 0 <= minutes < 60):
        raise vol.Invalid(f"Expected a time like 18:30, got {value!r}")
    return hours * 60 + minutes


def _clock(minutes: int) -> str:
    return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


def _validate(schedule: dict[str, Any]) -> dict[str, Any]:
    """Check that the timer can hold this, as far as its format is understood."""
    turn_on, turn_off = schedule["turn_on"], schedule["turn_off"]
    if turn_on == "time":
        if "on_time" not in schedule:
            raise vol.Invalid("on_time is required when turn_on is time")
    if turn_off == "time" and "off_time" not in schedule:
        raise vol.Invalid("off_time is required when turn_off is time")
    if turn_off == "duration":
        if turn_on != "time":
            raise vol.Invalid("A duration needs turn_on to be a time")
        if "duration" not in schedule:
            raise vol.Invalid("duration is required when turn_off is duration")
    if turn_on == "sunrise" and turn_off == "sunrise":
        raise vol.Invalid("A program can't run from sunrise to sunrise")
    if turn_on == turn_off == "time" and _minutes(schedule["on_time"]) == _minutes(schedule["off_time"]):
        raise vol.Invalid("on_time and off_time must differ")
    return schedule


SCHEDULE_FIELDS = {
    vol.Optional("days", default=list(DAYS)): vol.All(
        vol.Length(min=1), [vol.In(DAYS)], lambda days: sorted(set(days), key=DAYS.index)),
    vol.Required("turn_on"): vol.In(TURN_ON),
    vol.Optional("on_time"): str,
    vol.Optional("on_offset", default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=MAX_OFFSET)),
    vol.Required("turn_off"): vol.In(TURN_OFF),
    vol.Optional("off_time"): str,
    vol.Optional("off_offset", default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=MAX_OFFSET)),
    vol.Optional("duration"): vol.All(vol.Coerce(int), vol.Range(min=1, max=MINUTES_PER_DAY - 1)),
}


def validate_schedule(schedule: dict[str, Any]) -> dict[str, Any]:
    """Validate a schedule given as service fields."""
    for key in ("on_time", "off_time"):
        if key in schedule:
            _minutes(schedule[key])
    return _validate(schedule)


def encode(schedule: dict[str, Any]) -> bytes:
    """Turn a validated schedule into the timer's twelve bytes."""
    days = 0
    for day in schedule["days"]:
        days |= 1 << DAYS.index(day)
    # The off edge of an overnight event also covers the following days.
    off_days = days | ((days << 1 | days >> 6) & 0x7F)

    def time(minutes: int) -> list[int]:
        return [minutes // 60 % 24, minutes % 60, 0]

    turn_on, turn_off = schedule["turn_on"], schedule["turn_off"]
    if turn_on == "time":
        on_minutes = _minutes(schedule["on_time"])
        on = [1, days, *time(on_minutes), 1]
        if turn_off == "time" and _minutes(schedule["off_time"]) > on_minutes:
            off_days = days
        elif turn_off == "duration" and on_minutes + schedule["duration"] < MINUTES_PER_DAY:
            off_days = days
    else:
        on = [2 if turn_on == "sunrise" else 3, days, 1, 0, 0, schedule["on_offset"]]

    if turn_off == "time":
        off = [1, off_days, *time(_minutes(schedule["off_time"])), 0]
    elif turn_off == "sunrise":
        off = [2, off_days, 0, 0, 0, schedule["off_offset"]]
    else:
        off = [0x81, off_days, *time(_minutes(schedule["on_time"]) + schedule["duration"]), 0]
    return bytes(on + off)


def decode(raw: bytes) -> dict[str, Any] | None:
    """Read the timer's twelve bytes. None when anything differs from what has been decoded."""
    if len(raw) != 12:
        return None
    on, off = raw[:6], raw[6:]
    schedule: dict[str, Any] = {"days": [day for index, day in enumerate(DAYS) if on[1] & 1 << index]}
    if on[0] == 1:
        on_minutes = on[2] * 60 + on[3]
        schedule.update(turn_on="time", on_time=_clock(on_minutes))
    elif on[0] in (2, 3):
        schedule.update(turn_on="sunrise" if on[0] == 2 else "sunset", on_offset=on[5])
    else:
        return None
    if off[0] == 1:
        schedule.update(turn_off="time", off_time=_clock(off[2] * 60 + off[3]))
    elif off[0] == 2:
        schedule.update(turn_off="sunrise", off_offset=off[5])
    elif off[0] == 0x81 and schedule["turn_on"] == "time":
        length = (off[2] * 60 + off[3] - on_minutes) % MINUTES_PER_DAY
        schedule.update(turn_off="duration", duration=length)
    else:
        return None
    # Anything left over, such as an unexpected flag, means this isn't fully understood.
    try:
        checked = validate_schedule({"on_offset": 0, "off_offset": 0, **schedule})
    except vol.Invalid:
        return None
    if not schedule["days"] or encode(checked) != raw:
        return None
    return schedule
