"""Colour loops that the fixtures store and play by themselves.

Decoded from the Alliance iOS app's traffic. A fixture holds one two-colour loop and one
longer one, plus a few built-in animations. Storing a loop does not start it, so several lights can be prepared
first and then started together.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import voluptuous as vol

from .const import BROADCAST_ADDRESS
from .groups import validate_group_address

TRANSITIONS = {"jump": 0x00, "fade": 0x05}
# The range the app sends. The unit of the raw value is not known; larger is slower.
MIN_TIMING, MAX_TIMING, DEFAULT_TIMING = 0x31, 0xA6, 100
# The app stops at three colours. Eight worked on a real BL200, and nothing longer has been tried.
SLOTS = {2: 0x0B, **dict.fromkeys(range(3, 9), 0x0C)}
# Found by playing each slot on a BL200. Their colours and speed are fixed.
BUILT_IN = {"spectrum": 1, "pulse": 2, "slow_pulse": 3, "strobe": 6, "color_pulse": 7}
# Pure white plays on the white LEDs. This is the only level tried on a real fixture.
PURE_WHITE, WHITE_LEVEL = (255, 255, 255), 100
MAX_STEPS = 400


@dataclass(frozen=True)
class Animation:
    """Two to eight colours that repeat."""

    colors: tuple[tuple[int, int, int], ...]
    transition: str = "fade"
    timing: int = DEFAULT_TIMING

    @property
    def slot(self) -> int:
        """Return the fixture slot used for a loop of this length."""
        return SLOTS[len(self.colors)]

    def fragments(self) -> list[bytes]:
        """Return the ten-byte command parameters that store this loop in a fixture."""
        body = bytearray([self.slot, 0x80, len(self.colors)])
        for color in self.colors:
            channels = (0, 0, 0, 0, WHITE_LEVEL) if tuple(color) == PURE_WHITE else (*color, 0, 0)
            body += bytes([TRANSITIONS[self.transition], self.timing, *channels])
        body.append(sum(body) & 0xFF)
        message = bytes([len(body)]) + body
        chunks = [message[start:start + 9] for start in range(0, len(message), 9)]
        return [
            bytes([0x10 | index | (0x80 if index == len(chunks) - 1 else 0)]) + chunk
            for index, chunk in enumerate(chunks)
        ]


_RED, _GREEN, _BLUE, _WHITE = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)
_AMBER, _PURPLE = (255, 90, 0), (150, 0, 255)
_PALETTES = {
    "Red and green": (_RED, _GREEN),
    "Red, white and blue": (_RED, _WHITE, _BLUE),
    "Amber and purple": (_AMBER, _PURPLE),
    "Red, green and blue": (_RED, _GREEN, _BLUE),
}
EFFECTS: dict[str, Animation] = {
    f"{name} {transition}": Animation(colors, transition)
    for name, colors in _PALETTES.items() for transition in TRANSITIONS
}

BUILT_IN_EFFECTS = {name.replace("_", " ").capitalize(): name for name in BUILT_IN}
EFFECT_LIST = [*EFFECTS, *BUILT_IN_EFFECTS]


def mesh_target(value: Any) -> int:
    """Accept one light, a mesh group, or every light."""
    address = vol.Coerce(int)(value)
    if 1 <= address <= 254 or address == BROADCAST_ADDRESS:
        return address
    return validate_group_address(address)


_BYTE = vol.All(vol.Coerce(int), vol.Range(min=0, max=255))
_PERCENT = vol.All(vol.Coerce(int), vol.Range(min=0, max=100))
_COLOR = vol.All([_BYTE], vol.Length(min=3, max=3), vol.Coerce(tuple))

ANIMATION_SCHEMA = vol.All(vol.Schema({
    vol.Required("colors"): vol.All([_COLOR], vol.Length(min=min(SLOTS), max=max(SLOTS)), vol.Coerce(tuple)),
    vol.Optional("transition", default="fade"): vol.In(TRANSITIONS),
    vol.Optional("timing", default=DEFAULT_TIMING): vol.All(vol.Coerce(int), vol.Range(min=MIN_TIMING, max=MAX_TIMING)),
}), lambda data: Animation(**data))

PLAY_ACTIONS = ("play_animation", "play_built_in")
STEP_ACTIONS = ("on", "brightness_pct", "rgb_color", "color_temp_pct", "store_animation", *PLAY_ACTIONS)


def _one_action(step: dict[str, Any]) -> dict[str, Any]:
    if sum(action in step for action in STEP_ACTIONS) != 1:
        raise vol.Invalid(f"Each step needs exactly one of: {', '.join(STEP_ACTIONS)}")
    return step


STEP_SCHEMA = vol.All(vol.Schema({
    vol.Required("mesh_address"): mesh_target,
    vol.Optional("on"): vol.Boolean(),
    vol.Optional("brightness_pct"): _PERCENT,
    vol.Optional("rgb_color"): _COLOR,
    vol.Optional("color_temp_pct"): _PERCENT,
    vol.Optional("store_animation"): ANIMATION_SCHEMA,
    # The number of colours in the stored loop to start.
    vol.Optional("play_animation"): vol.All(vol.Coerce(int), vol.In(SLOTS)),
    vol.Optional("play_built_in"): vol.In(BUILT_IN),
}), _one_action)

SEQUENCE_SCHEMA = vol.Schema({
    vol.Optional("entry_id"): str,
    vol.Required("steps"): vol.All([STEP_SCHEMA], vol.Length(min=1, max=MAX_STEPS)),
})
