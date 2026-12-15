"""Animation packets match captured app traffic, and sequences keep their order."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import voluptuous as vol
from homeassistant.exceptions import HomeAssistantError

from custom_components.btalliance import coordinator as coordinator_module
from custom_components.btalliance.animations import EFFECTS, SEQUENCE_SCHEMA, Animation
from custom_components.btalliance.coordinator import BTAllianceMeshCoordinator
from custom_components.btalliance.light import BTAllianceMeshLight
from custom_components.btalliance.protocol import TelinkProtocol

RED, GREEN = (255, 0, 0), (0, 255, 0)


@pytest.mark.parametrize('animation,expected', [
    (Animation((RED, GREEN), 'fade', 0x31), ['10120b80020531ff0000', '110000053100ff000000', '92f7']),
    (Animation((RED, GREEN), 'jump', 0xA6), ['10120b800200a6ff0000', '11000000a600ff000000', '92d7']),
    (Animation(((0x11, 255, 0), (255, 6, 0), (0xAE, 0, 255)), 'fade', 0x97),
     ['10190c8003059711ff00', '1100000597ff06000000', '920597ae00ff000025']),
])
def test_fragments_match_capture(animation, expected):
    assert [part.hex() for part in animation.fragments()] == expected


@pytest.fixture
def hub(monkeypatch):
    hub = object.__new__(BTAllianceMeshCoordinator)
    hub.protocol = TelinkProtocol(bytes(6), 'Fulife', '2846')
    # Leave packets readable.
    monkeypatch.setattr(hub.protocol, '_encrypt_command', lambda data: data)
    hub.client = SimpleNamespace(write_gatt_char=AsyncMock())
    hub.login_valid, hub._management_active = True, False
    hub._command_lock = asyncio.Lock()
    hub.active_effects, hub.light_groups, hub.mesh_groups = {}, {}, {}
    hub.excluded_mesh_addresses, hub.excluded_mac_addresses = {9}, set()
    hub.device_metadata, hub.enrolled_mesh_addresses = {}, {3, 4}
    hub.infrastructure_mesh_addresses = set()
    hub.hass = None
    hub.entry = SimpleNamespace(async_create_background_task=lambda _, task, name: task.close())
    hub.delays = []

    async def sleep(seconds):
        hub.delays.append(seconds)
    monkeypatch.setattr(coordinator_module.asyncio, 'sleep', sleep)
    return hub


def sent(hub):
    return [(int.from_bytes(packet[5:7], 'little'), packet[7], packet[10:].hex().rstrip('0'))
            for packet in (call.args[1] for call in hub.client.write_gatt_char.await_args_list)]


@pytest.mark.asyncio
async def test_sequence_is_sent_once_in_order_with_starts_together(hub):
    steps = SEQUENCE_SCHEMA({'steps': [
        {'mesh_address': 65535, 'on': True},
        {'mesh_address': 0x8014, 'brightness_pct': 50},
        {'mesh_address': 3, 'rgb_color': [255, 0, 0]},
        {'mesh_address': 4, 'color_temp_pct': 10},
        {'mesh_address': 65535, 'store_animation': {'colors': [list(RED), list(GREEN)]}},
        {'mesh_address': 3, 'play_animation': 2},
        {'mesh_address': 4, 'play_animation': 2},
    ]})['steps']
    await hub.async_run_sequence(steps)
    assert [(address, opcode) for address, opcode, _ in sent(hub)] == [
        (65535, 0xD0), (0x8014, 0xD2), (3, 0xE2), (4, 0xE2),
        (65535, 0xFD), (65535, 0xFD), (65535, 0xFD), (3, 0xE2), (4, 0xE2)]
    assert sent(hub)[-1][2] == '0a0b'
    assert hub.delays == [0.35] * 7 + [0.06]


@pytest.mark.parametrize('step', [
    {'mesh_address': 3},
    {'mesh_address': 3, 'on': True, 'brightness_pct': 4},
    {'mesh_address': 0, 'on': True},
    {'mesh_address': 300, 'on': True},
    {'mesh_address': 3, 'play_animation': 9},
    {'mesh_address': 3, 'play_built_in': 'unknown'},
    {'mesh_address': 3, 'store_animation': {'colors': [RED] * 9}},
    {'mesh_address': 3, 'store_animation': {'colors': [RED]}},
    {'mesh_address': 3, 'store_animation': {'colors': [RED, GREEN], 'timing': 255}},
])
def test_schema_rejects_unsupported_steps(step):
    with pytest.raises(vol.Invalid):
        SEQUENCE_SCHEMA({'steps': [step]})


@pytest.mark.asyncio
async def test_sequence_refuses_excluded_lights_and_lost_connections(hub):
    with pytest.raises(HomeAssistantError, match='excluded'):
        await hub.async_run_sequence([{'mesh_address': 9, 'on': True}])
    hub.login_valid = False
    hub.async_connect = AsyncMock(return_value=False)
    with pytest.raises(HomeAssistantError, match='not connected'):
        await hub.async_run_sequence([{'mesh_address': 3, 'on': True}])
    hub.client.write_gatt_char.assert_not_awaited()


@pytest.mark.asyncio
async def test_effect_starts_and_a_colour_replaces_it(hub):
    light = object.__new__(BTAllianceMeshLight)
    light.coordinator, light._mesh_addr = hub, 3
    light.async_write_ha_state = Mock()
    name = 'Red and green fade'
    assert name in EFFECTS and name in light.effect_list
    await light.async_turn_on(effect=name)
    assert light.effect == name
    # On, stopped with a plain color, stored, started, and no separate burst of "on" commands.
    assert [opcode for _, opcode, _ in sent(hub)] == [0xD0] + [0xE2] * 2 + [0xFD] * 6 + [0xE2] * 2
    await light.async_turn_on(rgb_color=(1, 2, 3))
    assert light.effect is None


@pytest.mark.asyncio
async def test_built_in_effect_needs_no_upload(hub):
    light = object.__new__(BTAllianceMeshLight)
    light.coordinator, light._mesh_addr = hub, 3
    light.async_write_ha_state = Mock()
    assert 'Slow pulse' in light.effect_list
    await light.async_turn_on(effect='Slow pulse')
    assert light.effect == 'Slow pulse'
    assert [(opcode, body) for _, opcode, body in sent(hub)][-2:] == [(0xE2, '0a03')] * 2
    assert 0xFD not in [opcode for _, opcode, _ in sent(hub)]
    assert hub.delays[-1] == 0.06


def test_pure_white_uses_the_white_leds():
    message = b''.join(part[1:] for part in Animation((RED, (255, 255, 255)), 'jump').fragments())
    assert message[4:18] == bytes([0, 100, 255, 0, 0, 0, 0, 0, 100, 0, 0, 0, 0, 100])


def test_eight_colours_fit_one_upload():
    parts = Animation((RED, GREEN) * 4).fragments()
    assert [part[0] for part in parts] == [0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x96]
    message = b''.join(part[1:] for part in parts)
    assert message[0] == len(message) - 1 and message[1] == 0x0C and message[3] == 8
    assert sum(message[1:-1]) & 0xFF == message[-1]


def test_lights_are_unavailable_while_the_mesh_is_unreachable(hub):
    hub.last_update_success = True
    light = object.__new__(BTAllianceMeshLight)
    light.coordinator, light._mesh_addr = hub, 3
    assert light.available
    changed = Mock()
    hub._state_callbacks = {3: [changed]}
    hub.login_valid = False
    hub._notify_state_change(65535)
    assert not light.available
    changed.assert_called_once()


@pytest.mark.parametrize('device_type, expected', [(0xA013, True), (0xA0B6, True), (0xA0B7, True), (0xA008, False), (None, False)])
def test_range_extenders_are_relays(device_type, expected):
    from custom_components.btalliance.discovery import is_relay_device
    assert is_relay_device({'device_type': device_type}) is expected
