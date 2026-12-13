"""Config flow for Mcw Bluetooth integration."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.components import onboarding
from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback

from .const import (
    CONF_MOTION_EVENTS,
    CONF_SPELL_TIMEOUT,
    CONF_TFLITE_URL,
    DEFAULT_MOTION_EVENTS,
    DEFAULT_SPELL_TIMEOUT,
    DEFAULT_TFLITE_URL,
    DOMAIN,
)
from .mcb_ble import McbBluetoothDeviceData
from .mcw_ble import McwBluetoothDeviceData

# Checked in order; the first handler that claims the advertisement wins.
DEVICE_TYPES = [McwBluetoothDeviceData, McbBluetoothDeviceData]


@dataclasses.dataclass
class Discovery:
    """A discovered bluetooth device."""

    title: str
    discovery_info: BluetoothServiceInfoBleak
    device: McwBluetoothDeviceData | McbBluetoothDeviceData


def _title(discovery_info: BluetoothServiceInfoBleak, device: McwBluetoothDeviceData | McbBluetoothDeviceData) -> str:
    return device.title or device.get_device_name() or discovery_info.name


class McwConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Mcw Bluetooth."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> McwOptionsFlowHandler:
        """Get the options flow for this handler."""
        return McwOptionsFlowHandler(config_entry)

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._discovered_device: McwBluetoothDeviceData | McbBluetoothDeviceData | None = None
        self._discovered_devices: dict[str, Discovery] = {}

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        """Handle the bluetooth discovery step."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        for device_cls in DEVICE_TYPES:
            device = device_cls()
            if device.supported(discovery_info):
                title = _title(discovery_info, device)
                self.context["title_placeholders"] = {"name": title}
                self._discovery_info = discovery_info
                self._discovered_device = device
                return await self.async_step_bluetooth_confirm()

        return self.async_abort(reason="not_supported")

    async def async_step_bluetooth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Confirm discovery."""
        if user_input is not None or not onboarding.async_is_onboarded(self.hass):
            return self._async_get_or_create_entry()

        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders=self.context["title_placeholders"],
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle the user step to pick discovered device."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            discovery = self._discovered_devices[address]

            self.context["title_placeholders"] = {"name": discovery.title}

            self._discovery_info = discovery.discovery_info
            self._discovered_device = discovery.device

            return self._async_get_or_create_entry()

        current_addresses = self._async_current_ids(include_ignore=False)
        for discovery_info in async_discovered_service_info(self.hass):
            address = discovery_info.address
            if address in current_addresses or address in self._discovered_devices:
                continue
            for device_cls in DEVICE_TYPES:
                device = device_cls()
                if device.supported(discovery_info):
                    self._discovered_devices[address] = Discovery(
                        title=_title(discovery_info, device),
                        discovery_info=discovery_info,
                        device=device,
                    )
                    break

        if not self._discovered_devices:
            return self.async_abort(reason="no_devices_found")

        titles = {address: discovery.title for (address, discovery) in self._discovered_devices.items()}
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(titles)}),
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Handle a flow initialized by a reauth event."""
        # These BLE devices do not authenticate and persisted entries contain
        # serializable configuration only, never live device parser objects.
        return self.async_abort(reason="reauth_successful")

    def _async_get_or_create_entry(self, bindkey: str | None = None) -> ConfigFlowResult:
        data: dict[str, Any] = {}
        if bindkey:
            data["bindkey"] = bindkey

        if self._discovered_device is not None:
            data["device_type"] = self._discovered_device.device_type

        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=data)

        return self.async_create_entry(
            title=self.context["title_placeholders"]["name"],
            data=data,
        )


class McwOptionsFlowHandler(OptionsFlow):
    """Handle options flow for Mcw."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        """Initialize options flow."""
        super().__init__()
        self._config_entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_TFLITE_URL,
                        default=self._config_entry.options.get(
                            CONF_TFLITE_URL,
                            self._config_entry.data.get(CONF_TFLITE_URL, DEFAULT_TFLITE_URL),
                        ),
                    ): str,
                    vol.Required(
                        CONF_SPELL_TIMEOUT,
                        default=self._config_entry.options.get(
                            CONF_SPELL_TIMEOUT,
                            self._config_entry.data.get(CONF_SPELL_TIMEOUT, DEFAULT_SPELL_TIMEOUT),
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0)),
                    vol.Required(
                        CONF_MOTION_EVENTS,
                        default=self._config_entry.options.get(CONF_MOTION_EVENTS, DEFAULT_MOTION_EVENTS),
                    ): bool,
                }
            ),
        )
