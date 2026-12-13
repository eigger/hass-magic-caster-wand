"""Cast result event entity."""

from homeassistant.helpers import entity_registry as er

from custom_components.magic_caster_wand.mcw_ble.mcw_device import CAST_NOT_RECOGNIZED, CAST_RECOGNIZED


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
