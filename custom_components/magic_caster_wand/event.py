"""Cast result event entity for Magic Caster Wand."""

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import MANUFACTURER
from .mcw_ble import McwDevice
from .mcw_ble.mcw_device import CAST_NOT_RECOGNIZED, CAST_RECOGNIZED
from .runtime_data import MagicCasterWandConfigEntry, McwRuntimeData


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MagicCasterWandConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the cast result event entity for a wand."""
    data = entry.runtime_data
    if isinstance(data, McwRuntimeData):
        async_add_entities([McwCastResultEvent(data.address, data.device)])


class McwCastResultEvent(EventEntity):
    """Fires after every cast: recognized (with the spell) or not_recognized.

    not_recognized only fires when the spell detector actually ran, so a quick
    grip or a wand that did not move is not reported.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "cast_result"
    _attr_event_types = [CAST_RECOGNIZED, CAST_NOT_RECOGNIZED]
    _attr_icon = "mdi:magic-staff"

    def __init__(self, address: str, mcw: McwDevice) -> None:
        """Initialize the event entity."""
        self._address = address
        self._mcw = mcw
        self._identifier = address.replace(":", "")[-8:]
        self._attr_unique_id = f"mcw_{self._identifier}_cast_result"

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info."""
        return DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, self._address)},
            name=f"Magic Caster {self._mcw.device_label} {self._identifier}",
            manufacturer=MANUFACTURER,
            model=self._mcw.model if self._mcw else None,
        )

    async def async_added_to_hass(self) -> None:
        """Listen for cast results from the wand."""
        await super().async_added_to_hass()
        self.async_on_remove(self._mcw.add_cast_result_listener(self._handle_cast_result))

    @callback
    def _handle_cast_result(self, result: str, spell: str | None) -> None:
        self._trigger_event(result, {"spell": spell} if spell else None)
        self.async_write_ha_state()
