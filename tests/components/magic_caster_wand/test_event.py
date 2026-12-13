"""Cast result event entity."""

import numpy as np
from homeassistant.helpers import entity_registry as er

from custom_components.magic_caster_wand.mcw_ble.mcw_device import CAST_NOT_RECOGNIZED, CAST_RECOGNIZED
from custom_components.magic_caster_wand.mcw_ble.parser import McwDevice
from custom_components.magic_caster_wand.mcw_ble.spell_detector import SpellDetectionError
from custom_components.magic_caster_wand.mcw_ble.spell_tracker import SpellTracker


async def test_cast_result_event(hass, entry, bluetooth_transport):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    event_id = next(entity.entity_id for entity in entities if entity.domain == "event")
    assert next(e for e in entities if e.domain == "event").unique_id.endswith("_cast_result")
    device = entry.runtime_data.device

    device._notify_cast_result(CAST_RECOGNIZED, "Lumos")
    await hass.async_block_till_done()
    state = hass.states.get(event_id)
    assert state.attributes["event_type"] == CAST_RECOGNIZED
    assert state.attributes["spell"] == "Lumos"

    device._notify_cast_result(CAST_NOT_RECOGNIZED)
    await hass.async_block_till_done()
    state = hass.states.get(event_id)
    assert state.attributes["event_type"] == CAST_NOT_RECOGNIZED
    assert "spell" not in state.attributes

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert device._cast_result_listeners == []


class StubDetector:
    """Detector double: returns ``spell``, or raises ``error`` when set."""

    is_active = True

    def __init__(self, spell=None, error=None):
        self.spell = spell
        self.error = error

    async def detect(self, positions, confidence_threshold):
        if self.error:
            raise self.error
        return self.spell


def make_casting_device(detector, *, moved=True):
    """A device whose tracker holds a finished recording and the given detector."""
    device = McwDevice("AA:BB:CC:DD:EE:FF")
    device._spell_tracker = SpellTracker(detector)
    device._imu_streaming = True
    state = device._spell_tracker._state
    state.position_count = 200
    if moved:
        state.points[:200, 0] = np.linspace(0, 300, 200)
        state.points[:200, 1] = np.linspace(0, 100, 200)
    else:
        state.points[:200] = 0
    results = []
    device.add_cast_result_listener(lambda result, spell: results.append((result, spell)))
    return device, results


async def test_still_stroke_fires_no_event():
    device, results = make_casting_device(StubDetector("Lumos"), moved=False)
    await device._async_stop_and_detect_spell()
    assert results == []


async def test_no_match_fires_not_recognized():
    device, results = make_casting_device(StubDetector(None))
    await device._async_stop_and_detect_spell()
    assert results == [(CAST_NOT_RECOGNIZED, None)]


async def test_detector_failure_fires_no_event():
    device, results = make_casting_device(StubDetector(error=SpellDetectionError("server down")))
    await device._async_stop_and_detect_spell()
    assert results == []


async def test_hit_fires_recognized_without_a_coordinator():
    device, results = make_casting_device(StubDetector("Lumos"))
    assert device._coordinator_spell is None
    await device._async_stop_and_detect_spell()
    assert results == [(CAST_RECOGNIZED, "Lumos")]


def test_native_spell_callback_ignores_awaiting():
    device = McwDevice("AA:BB:CC:DD:EE:FF")
    results = []
    device.add_cast_result_listener(lambda result, spell: results.append((result, spell)))
    device._callback_spell("awaiting")
    assert results == []
    device._callback_spell("Lumos")
    assert results == [(CAST_RECOGNIZED, "Lumos")]
