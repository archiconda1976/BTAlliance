"""The iTimer Pro program format, checked against itPRO's own traffic."""

import pytest
import voluptuous as vol

from custom_components.btalliance.timer_schedule import SCHEDULE_FIELDS, decode, encode, validate_schedule

SCHEMA = vol.Schema(vol.All(SCHEDULE_FIELDS, validate_schedule))

# 6:30 AM for two hours on Tuesday and Thursday, as itPRO wrote it.
MORNING = {"days": ["tue", "thu"], "turn_on": "time", "on_time": "06:30", "turn_off": "duration", "duration": 120}
MORNING_BYTES = bytes.fromhex("010a061e0001810a081e0000")
# 10:37 PM to 15 minutes before sunrise on Monday, Wednesday and Friday.
OVERNIGHT = {"days": ["mon", "wed", "fri"], "turn_on": "time", "on_time": "22:37",
             "turn_off": "sunrise", "off_offset": 15}
OVERNIGHT_BYTES = bytes.fromhex("011516250001023f0000000f")


@pytest.mark.parametrize(("schedule", "raw"), [(MORNING, MORNING_BYTES), (OVERNIGHT, OVERNIGHT_BYTES)])
def test_programs_match_the_capture(schedule, raw):
    assert encode(SCHEMA(schedule)) == raw
    decoded = decode(raw)
    assert SCHEMA(decoded) == SCHEMA(schedule)


@pytest.mark.parametrize("schedule", [
    {"days": ["sun"], "turn_on": "sunset", "on_offset": 20, "turn_off": "time", "off_time": "23:00"},
    {"days": ["sat"], "turn_on": "time", "on_time": "23:00", "turn_off": "duration", "duration": 180},
    {"days": ["sat", "sun"], "turn_on": "sunrise", "turn_off": "time", "off_time": "09:00"},
    {"days": ["mon"], "turn_on": "time", "on_time": "01:00", "turn_off": "time", "off_time": "00:59"},
    {"turn_on": "sunset", "turn_off": "sunrise"},
])
def test_programs_survive_storing(schedule):
    checked = SCHEMA(schedule)
    assert SCHEMA(decode(encode(checked))) == checked


def test_overnight_off_edge_covers_the_next_day():
    raw = encode(SCHEMA({"days": ["sun"], "turn_on": "time", "on_time": "22:00", "turn_off": "time", "off_time": "01:00"}))
    assert raw[1] == 0b100_0000
    assert raw[7] == 0b100_0001


@pytest.mark.parametrize("schedule", [
    {"days": [], "turn_on": "time", "on_time": "00:00", "turn_off": "time", "off_time": "01:00"},
    {"turn_on": "time", "on_time": "01:00", "turn_off": "time", "off_time": "01:00"},
    {"turn_on": "sunset", "turn_off": "duration", "duration": 60},
    {"turn_on": "sunset", "on_offset": 60, "turn_off": "time", "off_time": "00:00"},
    {"turn_on": "sunrise", "turn_off": "sunrise"},
    {"turn_on": "time", "turn_off": "sunrise"},
    {"turn_on": "time", "on_time": "25:00", "turn_off": "sunrise"},
])
def test_programs_the_timer_cant_hold_are_refused(schedule):
    with pytest.raises(vol.Invalid):
        SCHEMA(schedule)


def test_unfamiliar_bytes_are_not_guessed_at():
    assert decode(bytes(12)) is None
    assert decode(MORNING_BYTES[:-1]) is None
    assert decode(bytes.fromhex("010a061e0001810a081e0001")) is None
