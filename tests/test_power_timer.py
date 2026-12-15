"""The iTimer Pro answers as captured, without a radio."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components import btalliance
from custom_components.btalliance import config_flow, power_timer
from custom_components.btalliance.power_timer import (
    PowerTimerClient, PowerTimerCoordinator, WrongPin, build_frame, parse_frame)
from custom_components.btalliance.select import PowerTimerProgram
from custom_components.btalliance.switch import PowerTimerSwitch

ADDRESS = 'AA:BB:CC:00:11:22'


class FakeTimer:
    """Replies the way the captured timer did."""

    def __init__(self):
        self.is_connected, self.is_on, self.program, self.drop, self.requests = True, True, 2, 0, []
        self.events = {1: bytes.fromhex('037f01000000027f00000000'), 2: bytes.fromhex('037f01000000017f00000000'),
                       3: bytes.fromhex('010a061e0001810a081e0000')}
        self.names = {3: b'Porch'}
        self.clock = bytes([0, 1, 1, 6, 0, 0, 0])

    async def start_notify(self, _uuid, handler):
        self.handler = handler

    async def disconnect(self):
        self.is_connected = False

    async def write_gatt_char(self, _uuid, data, response):
        assert response is False
        sequence, opcode, payload = parse_frame(data)
        self.requests.append((opcode, payload))
        if self.drop:
            self.drop -= 1
            return
        if opcode == 0x10:
            reply = bytes([payload != b'123456'])
        elif opcode == 0x01:
            if payload[0]:
                self.is_on = payload[0] == 1
            reply = bytes([1 if self.is_on else 2, 0, 0])
        elif opcode == 0x24:
            self.program, reply = payload[0], b'\x00'
        elif opcode == 0x26:
            reply = bytes([self.program])
        elif opcode == 0x28:
            reply = bytes((sorted(self.events) + [0] * 10)[:10])
        elif opcode == 0x46:
            reply = self.names.get(payload[0], b'').ljust(15, b'\x00')
        elif opcode == 0x32:
            reply = bytes([1 if payload[0] in self.events else 0])
        elif opcode == 0x34:
            reply = bytes([payload[0], 1]) + self.events.get(payload[0], bytes(12))
        elif opcode == 0x30:
            self.events[payload[0]], reply = payload[2:], b'\x00'
        elif opcode == 0x20:
            self.events.pop(payload[0], None)
            reply = b'\x00'
        elif opcode == 0x44:
            self.names.pop(payload[0], None)
            reply = b'\x00'
        elif opcode == 0x0D:
            reply = bytes([7, 18, 16, 43])
        elif opcode == 0x16:
            if any(payload):
                self.clock = payload
            reply = self.clock
        # A load reading can arrive first and must not be taken for the answer.
        self.handler(None, bytearray.fromhex('a51a800c00022d000469000202004e00'))
        self.handler(None, bytearray(build_frame(sequence, opcode + 1, reply)))


@pytest_asyncio.fixture
async def timer(tmp_path, monkeypatch):
    fake = FakeTimer()
    hass = HomeAssistant(str(tmp_path))
    monkeypatch.setattr(power_timer, 'REPLY_TIMEOUT', 0.01)
    monkeypatch.setattr(power_timer, 'SETTLE', 0)
    monkeypatch.setattr(power_timer, 'async_call_later', Mock(return_value=Mock()))
    monkeypatch.setattr(power_timer, 'establish_connection', AsyncMock(return_value=fake))
    monkeypatch.setattr(power_timer.bluetooth, 'async_ble_device_from_address', Mock(return_value=object()))
    entry = SimpleNamespace(entry_id='timer', title='iTimer Pro', domain='btalliance', pref_disable_polling=False,
                            async_on_unload=Mock(), state=None)
    hub = PowerTimerCoordinator(hass, entry, PowerTimerClient(hass, ADDRESS, '123456'))
    return SimpleNamespace(fake=fake, hub=hub, hass=hass)


def test_frames_match_capture():
    assert build_frame(5, 1, bytes([1, 0, 0])).hex() == 'a5150103010000'
    assert build_frame(13, 0x10, b'246802').hex() == 'a51d1006323436383032'
    assert parse_frame(bytes.fromhex('a51d11')) is None
    assert parse_frame(bytes.fromhex('a5110e0407')) is None


@pytest.mark.asyncio
async def test_reads_power_and_named_programs(timer):
    timer.hub.data = await timer.hub._async_update_data()
    assert timer.hub.data['programs'] == {1: 'Dusk to Dawn', 2: 'Dusk to Midnight', 3: 'Porch'}
    assert (timer.hub.data['is_on'], timer.hub.data['active_program']) == (True, 2)
    assert (timer.hub.data['sunrise'], timer.hub.data['sunset']) == ('07:18', '16:43')
    select = PowerTimerProgram(timer.hub, 'timer')
    assert select.options == ['Dusk to Dawn', 'Dusk to Midnight', 'Porch']
    assert select.current_option == 'Dusk to Midnight'
    # One connection and one PIN check serve the whole refresh.
    assert [opcode for opcode, _ in timer.fake.requests].count(0x10) == 1


@pytest.mark.asyncio
async def test_switches_power_after_a_lost_packet(timer):
    timer.hub.data = {'is_on': True, 'active_program': 2, 'programs': {}}
    switch = PowerTimerSwitch(timer.hub, 'timer')
    timer.fake.drop = 1
    await switch.async_turn_off()
    assert timer.fake.is_on is False and switch.is_on is False
    await switch.async_turn_on()
    assert timer.fake.is_on is True and switch.is_on is True


@pytest.mark.asyncio
async def test_silence_and_a_wrong_pin_let_go_of_the_timer(timer):
    timer.fake.drop = 99
    with pytest.raises(HomeAssistantError, match='did not answer'):
        await timer.hub.async_set_power(False)
    assert not timer.fake.is_connected
    timer.fake.drop, timer.fake.is_connected, timer.hub.client.pin = 0, True, '000000'
    with pytest.raises(WrongPin):
        await timer.hub.async_set_power(False)
    assert not timer.fake.is_connected and timer.fake.is_on


@pytest.mark.asyncio
async def test_programs_are_listed_with_their_schedules(timer):
    timer.hub.data = await timer.hub._async_update_data()
    programs = {program['program']: program for program in timer.hub.program_list()}
    assert programs[2] == {'program': 2, 'name': 'Dusk to Midnight', 'events': 1, 'built_in': True, 'active': True,
                           'editable': False, 'schedule': {
                               'days': ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'], 'turn_on': 'sunset',
                               'on_offset': 0, 'turn_off': 'time', 'off_time': '00:00'}}
    assert programs[3]['editable'] and programs[3]['schedule'] == {
        'days': ['tue', 'thu'], 'turn_on': 'time', 'on_time': '06:30', 'turn_off': 'duration', 'duration': 120}


@pytest.mark.asyncio
async def test_the_clock_is_set_only_when_it_drifts(timer):
    await timer.hub._async_update_data()
    sets = [payload for opcode, payload in timer.fake.requests if opcode == 0x16 and any(payload)]
    assert len(sets) == 1
    timer.fake.requests.clear()
    await timer.hub._async_update_data()
    assert not [payload for opcode, payload in timer.fake.requests if opcode == 0x16 and any(payload)]


@pytest.mark.asyncio
async def test_saving_a_program_writes_it_and_reads_it_back(timer):
    timer.hub.data = await timer.hub._async_update_data()
    timer.hub.async_refresh = AsyncMock()
    timer.hub.async_request_refresh = AsyncMock()
    schedule = btalliance.SAVE_POWER_TIMER_PROGRAM_SCHEMA(
        {'days': ['mon', 'wed', 'fri'], 'turn_on': 'time', 'on_time': '22:37', 'turn_off': 'sunrise', 'off_offset': 15})
    schedule = {key: value for key, value in schedule.items() if key not in ('entry_id', 'program')}
    assert await timer.hub.async_save_program(None, schedule) == 4
    assert timer.fake.events[4].hex() == '011516250001023f0000000f'
    with pytest.raises(HomeAssistantError, match='built-in'):
        await timer.hub.async_save_program(2, schedule)


@pytest.mark.asyncio
async def test_deleting_the_running_program_switches_to_a_built_in_one_first(timer):
    timer.fake.program = 3
    timer.hub.data = await timer.hub._async_update_data()
    timer.hub.async_request_refresh = AsyncMock()
    await timer.hub.async_delete_program(3)
    assert timer.fake.program == 2 and 3 not in timer.fake.events and 3 not in timer.fake.names
    with pytest.raises(HomeAssistantError, match='built-in'):
        await timer.hub.async_delete_program(1)


def test_program_services_refuse_what_the_timer_cant_hold():
    with pytest.raises(vol.Invalid):
        btalliance.POWER_TIMER_PROGRAM_SCHEMA({'program': 11})
    with pytest.raises(vol.Invalid):
        btalliance.SAVE_POWER_TIMER_PROGRAM_SCHEMA({'turn_on': 'sunset', 'turn_off': 'duration', 'duration': 30})
    assert btalliance.SAVE_POWER_TIMER_PROGRAM_SCHEMA({'turn_on': 'sunset', 'turn_off': 'sunrise'})['days'] == [
        'mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']


@pytest.mark.asyncio
async def test_unknown_commands_never_reach_the_timer(timer):
    with pytest.raises(HomeAssistantError, match='Unsupported'):
        await timer.hub.client.async_request(0x7F, b'')


@pytest.mark.asyncio
async def test_light_services_never_pick_the_timer(timer):
    timer.hass.data['btalliance'] = {'timer': timer.hub}
    with pytest.raises(HomeAssistantError, match='No active'):
        await btalliance._get_coordinator(timer.hass, SimpleNamespace(data={}))
    with pytest.raises(HomeAssistantError, match='power timer'):
        await btalliance._get_coordinator(timer.hass, SimpleNamespace(data={'entry_id': 'timer'}))
    assert btalliance._get_power_timer(timer.hass, None) is timer.hub


@pytest.mark.asyncio
async def test_setup_checks_the_pin(timer, monkeypatch):
    seen = [SimpleNamespace(address=ADDRESS, manufacturer_data={power_timer.MANUFACTURER_ID: b'\x00'},
                            service_uuids=[], name='Alliance', rssi=-60)]
    monkeypatch.setattr(config_flow.bluetooth, 'async_discovered_service_info', lambda _hass: seen)
    flow = config_flow.BTAllianceConfigFlow()
    flow.hass, flow.context = timer.hass, {}
    flow._async_current_entries = lambda: []
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    menu = await flow.async_step_user()
    assert menu['menu_options'] == ['network', 'power_timer']
    assert (await flow.async_step_network())['type'] == 'form'
    assert (await flow.async_step_power_timer({'pin': '12'}))['errors'] == {'base': 'invalid_pin'}
    assert (await flow.async_step_power_timer({'pin': '000000'}))['errors'] == {'base': 'invalid_pin'}
    timer.fake.is_connected = True
    result = await flow.async_step_power_timer({'pin': '123456'})
    assert result['data'] == {'entry_type': 'power_timer', 'address': ADDRESS, 'pin': '123456'}
    assert not timer.fake.is_connected


@pytest.mark.asyncio
async def test_returning_power_reconnects_the_lights(timer):
    timer.hub.data = {'is_on': False, 'active_program': 2, 'programs': {}}
    power_timer.async_call_later.reset_mock()
    await timer.hub.async_set_power(True)
    retries = [call.args[1:] for call in power_timer.async_call_later.call_args_list
               if call.args[1] in power_timer.LIGHT_RETRY_DELAYS]
    assert [delay for delay, _ in retries] == [6, 12, 25]
    waiting = SimpleNamespace(login_valid=False, gateway_candidate_failures={'x': 1}, async_request_refresh=AsyncMock())
    ready = SimpleNamespace(login_valid=True, async_request_refresh=AsyncMock())
    timer.hass.data['btalliance'] = {'timer': timer.hub, 'a': waiting, 'b': ready}
    await retries[0][1](None)
    waiting.async_request_refresh.assert_awaited_once()
    assert not waiting.gateway_candidate_failures
    ready.async_request_refresh.assert_not_awaited()
