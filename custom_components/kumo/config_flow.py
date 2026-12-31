"""Config flow for Kumo integration."""

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant import config_entries, core, exceptions
from homeassistant.core import callback
from homeassistant.data_entry_flow import Optional
from homeassistant.helpers import selector
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from pykumo import CanadaAppVersion, CanadaLoginError, KumoCloudAccount, KumoRegion
from requests.exceptions import ConnectionError

from .const import (
    CONF_CANADA_APP_VERSION,
    CONF_CONNECT_TIMEOUT,
    CONF_DEVICE_TOKEN,
    CONF_POST_COMMAND_REFRESH_DELAY,
    CONF_REGION,
    CONF_RESPONSE_TIMEOUT,
    CONF_SCAN_INTERVAL,
    DEFAULT_POST_COMMAND_REFRESH_DELAY,
    DEFAULT_SCAN_INTERVAL,
    DHCP_DISCOVERED_KEY,
    DOMAIN,
)
from .storage import async_load_kumo_cache, async_save_kumo_cache

_LOGGER = logging.getLogger(__name__)
EDIT_KEY = "edit_selection"
EDIT_TIMEOUT = "Timeouts"
EDIT_UNITS = "Unit Settings"

_REGION_OPTIONS: list[selector.SelectOptionDict] = [
    {"value": KumoRegion.US.value, "label": "United States"},
    {"value": KumoRegion.CANADA.value, "label": "Canada"},
]
_CANADA_APP_VERSION_OPTIONS: list[selector.SelectOptionDict] = [
    {
        "value": CanadaAppVersion.V2_2_0.value,
        "label": "2.2.0 (legacy JSON, no device token — try first)",
    },
    {
        "value": CanadaAppVersion.V2_28_5.value,
        "label": "2.28.5 (mobile app format, optional device token)",
    },
]
_US_REGION_COUNTRIES = frozenset({"US", "PR", "VI", "GU", "AS", "MP"})


class PlaceholderAccount:
    """Placeholder class to make tests pass."""

    def __init__(self, username, password):
        """Initialize."""
        self.username = username
        self.password = password


# ── Zone table helpers ──────────────────────────────────────
# The kumo_dict structure nests units in children[].zoneTable and
# optionally children[].children[].zoneTable. These helpers avoid
# repeating that traversal pattern throughout the code.


def _iter_zone_units(kumo_cache):
    """Yield (serial, raw_unit) for every unit in the zone tables."""
    try:
        for child in kumo_cache[2]["children"]:
            for serial, raw_unit in child["zoneTable"].items():
                yield serial, raw_unit
            for grandchild in child.get("children", []):
                for serial, raw_unit in grandchild["zoneTable"].items():
                    yield serial, raw_unit
    except (KeyError, IndexError, TypeError):
        pass


def _get_unit_label(raw_unit, serial=""):
    """Get a display label for a unit, handling blank labels."""
    label = raw_unit.get("label", "").strip()
    if not label:
        serial = serial or raw_unit.get("serial", "unknown")
        label = f"Unit {serial[-6:]}"
    return label


def _set_unit_fields(
    kumo_cache,
    label: str,
    address: str | None = None,
    password: str | None = None,
    crypto_serial: str | None = None,
) -> None:
    """Set address and/or unit credentials for the unit matching `label`."""
    for serial, raw_unit in _iter_zone_units(kumo_cache):
        if _get_unit_label(raw_unit, serial) == label:
            if address and address.strip():
                raw_unit["address"] = address.strip()
            if password and password.strip():
                raw_unit["password"] = password.strip()
            if crypto_serial and crypto_serial.strip():
                raw_unit["cryptoSerial"] = crypto_serial.strip()
            return


def _merge_cache_addresses(kumo_cache, cached_json):
    """Merge IP addresses from cached_json into kumo_cache where missing."""
    # Build lookup of cached addresses
    cached_addresses = {}
    for serial, raw_unit in _iter_zone_units(cached_json):
        addr = raw_unit.get("address")
        if addr and addr not in ("N/A", "empty"):
            cached_addresses[serial] = addr

    if not cached_addresses:
        return False

    merged = False
    for serial, raw_unit in _iter_zone_units(kumo_cache):
        if not raw_unit.get("address") and serial in cached_addresses:
            raw_unit["address"] = cached_addresses[serial]
            merged = True

    return merged


def _default_region_for_hass(hass: core.HomeAssistant) -> str | None:
    """Return default KumoRegion value for HA's country, or None if unrecognized."""
    country = hass.config.country
    if country == "CA":
        return KumoRegion.CANADA.value
    if country is None or country in _US_REGION_COUNTRIES:
        return KumoRegion.US.value
    return None


def _default_canada_app_version_for_entry(entry_data: Mapping[str, Any]) -> str:
    """Return stored Canada appVersion, inferring 2.28.5 for legacy 1.1.0b1 token entries."""
    stored = entry_data.get(CONF_CANADA_APP_VERSION)
    if stored in (v.value for v in CanadaAppVersion):
        return stored
    if entry_data.get(CONF_DEVICE_TOKEN):
        return CanadaAppVersion.V2_28_5.value
    return CanadaAppVersion.V2_2_0.value


def _build_credentials_schema(
    default_region: str | None,
    default_username: str = "",
    default_canada_app_version: str = CanadaAppVersion.V2_2_0.value,
) -> vol.Schema:
    """Build the credentials form schema with conditional Canada fields.

    - ``canada_app_version`` is shown only when Region is Canada.
    - ``device_token`` is optional and shown only when Region is Canada AND
      ``canada_app_version`` is ``2.28.5``.
    - Never pre-fills password or device_token defaults so stored secrets are
      not serialized in flow API responses.
    """
    region_key = (
        vol.Required(CONF_REGION, default=default_region)
        if default_region is not None
        else vol.Required(CONF_REGION)
    )
    username_key = (
        vol.Required("username", default=default_username)
        if default_username
        else vol.Required("username")
    )
    canada_app_version_key = Optional(
        CONF_CANADA_APP_VERSION,
        default=default_canada_app_version,
        visible={"field": CONF_REGION, "value": KumoRegion.CANADA.value},
    )
    token_key = Optional(
        CONF_DEVICE_TOKEN,
        visible=[
            {"field": CONF_REGION, "value": KumoRegion.CANADA.value},
            {
                "field": CONF_CANADA_APP_VERSION,
                "value": CanadaAppVersion.V2_28_5.value,
            },
        ],
    )

    password_selector = selector.TextSelector(
        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
    )

    return vol.Schema(
        {
            region_key: selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=_REGION_OPTIONS,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            username_key: str,
            vol.Required("password"): password_selector,
            canada_app_version_key: selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=_CANADA_APP_VERSION_OPTIONS,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            token_key: password_selector,
        }
    )


def _build_entry_data(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Build normalized config entry data from validated user input."""
    region = user_input[CONF_REGION]
    data: dict[str, Any] = {
        "username": user_input["username"],
        "password": user_input["password"],
        CONF_REGION: region,
    }
    if region == KumoRegion.CANADA.value:
        app_version = (
            user_input.get(CONF_CANADA_APP_VERSION) or CanadaAppVersion.V2_2_0.value
        )
        data[CONF_CANADA_APP_VERSION] = app_version
        token = (user_input.get(CONF_DEVICE_TOKEN) or "").strip()
        if app_version == CanadaAppVersion.V2_28_5.value and token:
            data[CONF_DEVICE_TOKEN] = token
    return data


def _resolve_region_input(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize region-specific fields before validation.

    For Canada:
    - ``2.2.0`` never sends or stores a ``device_token``.
    - ``2.28.5`` omits ``device_token`` completely when left blank.
    """
    resolved = dict(user_input)
    region = resolved[CONF_REGION]
    if region == KumoRegion.CANADA.value:
        app_version = (
            resolved.get(CONF_CANADA_APP_VERSION) or CanadaAppVersion.V2_2_0.value
        )
        resolved[CONF_CANADA_APP_VERSION] = app_version
        if app_version == CanadaAppVersion.V2_2_0.value:
            resolved.pop(CONF_DEVICE_TOKEN, None)
        else:
            entered_token = (resolved.get(CONF_DEVICE_TOKEN) or "").strip()
            if entered_token:
                resolved[CONF_DEVICE_TOKEN] = entered_token
            else:
                resolved.pop(CONF_DEVICE_TOKEN, None)
    else:
        resolved.pop(CONF_CANADA_APP_VERSION, None)
        resolved.pop(CONF_DEVICE_TOKEN, None)
    return resolved


def _build_unit_list(kumo_cache) -> list[dict[str, Any]]:
    """Build the list of units for IP assignment checks."""
    return [
        {
            "label": _get_unit_label(raw_unit, serial),
            "ip_address": raw_unit.get("address", "empty") or "empty",
            "mac": raw_unit.get("mac", "unknown"),
            "serial": serial,
        }
        for serial, raw_unit in _iter_zone_units(kumo_cache)
    ]


# ── Validation ──────────────────────────────────────────────


async def validate_input(hass: core.HomeAssistant, data):
    """Validate the user input and return an authenticated account.

    Returns {"title": ..., "account": KumoCloudAccount}.
    """
    # Collect DHCP-discovered IPs
    candidate_ips = hass.data.get(DHCP_DISCOVERED_KEY, {})
    region = data[CONF_REGION]
    device_token = (data.get(CONF_DEVICE_TOKEN) or "").strip() or None
    canada_app_version = (
        data.get(CONF_CANADA_APP_VERSION) if region == KumoRegion.CANADA.value else None
    )

    account = KumoCloudAccount(
        data["username"],
        data["password"],
        region=region,
        device_token=device_token,
        canada_app_version=canada_app_version,
    )
    try:
        result = await hass.async_add_executor_job(
            account.try_setup, candidate_ips, True
        )
    except ConnectionError as err:
        raise CannotConnect from err

    if not result:
        canada_error = getattr(account, "last_canada_error", None)
        if canada_error == CanadaLoginError.INVALID_DEVICE_TOKEN:
            raise InvalidDeviceToken
        if canada_error == CanadaLoginError.CANNOT_CONNECT:
            raise CannotConnect
        if canada_error == CanadaLoginError.SERVER_REJECTED:
            raise ServerRejected
        if canada_error == CanadaLoginError.INVALID_RESPONSE:
            raise InvalidResponse
        if canada_error == CanadaLoginError.NO_DEVICES:
            raise NoDevicesFound
        raise InvalidAuth

    return {"title": data["username"], "account": account}


# ── Config Flow ─────────────────────────────────────────────


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Kumo."""

    VERSION = 1

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo):
        """Handle discovery of a Kumo adapter via DHCP."""
        _LOGGER.info(
            "Discovered Kumo adapter via DHCP: %s (%s)",
            discovery_info.ip,
            discovery_info.macaddress,
        )
        # Store the MAC->IP mapping for later use during setup
        discovered = self.hass.data.setdefault(DHCP_DISCOVERED_KEY, {})
        discovered[discovery_info.macaddress] = discovery_info.ip

        # Use MAC address as unique ID for this flow to allow users to ignore
        # specific false-positive discoveries.
        await self.async_set_unique_id(discovery_info.macaddress)
        self._abort_if_unique_id_configured()

        # If we already have any Kumo entry, we just absorb the discovery
        # silently into the candidate list and trigger a reload to pick it up.
        current_entries = self._async_current_entries()
        if current_entries:
            for entry in current_entries:
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
            return self.async_abort(reason="already_configured")

        # Prompt the user to set up the integration
        return await self.async_step_user()

    async def async_step_user(self, user_input=None):
        """Handle the initial step."""
        errors: dict[str, str] = {}
        default_region = _default_region_for_hass(self.hass)
        default_username = ""
        default_canada_app_version = CanadaAppVersion.V2_2_0.value
        self._reconfigure_entry = None
        self._reconfigure_data = None

        if user_input is not None:
            default_region = user_input[CONF_REGION]
            default_username = user_input.get("username", "")
            default_canada_app_version = (
                user_input.get(CONF_CANADA_APP_VERSION) or default_canada_app_version
            )

            # Set unique ID to the domain for the actual config entry.
            await self.async_set_unique_id(DOMAIN)
            self._abort_if_unique_id_configured()

            resolved_input = _resolve_region_input(user_input)
            try:
                info = await validate_input(self.hass, resolved_input)
                account = info["account"]

                self.kumo_cache = await self.hass.async_add_executor_job(
                    account.get_raw_json
                )
                self.user_account_setup = _build_entry_data(resolved_input)
                self.title = info["title"]

                # Merge cached addresses so manually-configured IPs aren't lost
                cached_json = await async_load_kumo_cache(self.hass)
                if cached_json and _merge_cache_addresses(self.kumo_cache, cached_json):
                    _LOGGER.info("Merged IP addresses from existing cache")

                self.units = _build_unit_list(self.kumo_cache)
                if any(u["ip_address"] == "empty" for u in self.units):
                    return await self.async_step_request_ips()
                await async_save_kumo_cache(self.hass, self.kumo_cache)
                return self.async_create_entry(
                    title=info["title"],
                    data=self.user_account_setup,
                )
            except InvalidDeviceToken:
                errors[CONF_DEVICE_TOKEN] = "invalid_device_token"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except ServerRejected:
                errors["base"] = "server_rejected"
            except InvalidResponse:
                errors["base"] = "invalid_response"
            except NoDevicesFound:
                errors["base"] = "no_devices"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="user",
            data_schema=_build_credentials_schema(
                default_region=default_region,
                default_username=default_username,
                default_canada_app_version=default_canada_app_version,
            ),
            errors=errors,
        )

    async def async_step_request_ips(self, user_input=None):
        data_schema = {}
        for x in self.units:
            if x["ip_address"] == "empty":
                data_schema[
                    vol.Required(x["label"], default=x["label"] + " " + x["mac"])
                ] = str

        if user_input is not None:
            for label, ip_addr in user_input.items():
                _set_unit_fields(self.kumo_cache, label, address=ip_addr)
            await async_save_kumo_cache(self.hass, self.kumo_cache)
            if getattr(self, "_reconfigure_entry", None) is not None:
                return self.async_update_reload_and_abort(
                    self._reconfigure_entry,
                    data=self._reconfigure_data,
                )
            return self.async_create_entry(
                title=self.title,
                data=self.user_account_setup,
            )
        return self.async_show_form(
            step_id="request_ips",
            data_schema=vol.Schema(data_schema),
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Handle reauthentication request."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Confirm reauthentication with updated KumoCloud credentials."""
        reauth_entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        default_region = reauth_entry.data.get(CONF_REGION) or KumoRegion.US.value
        default_username = reauth_entry.data.get("username", "")
        default_canada_app_version = _default_canada_app_version_for_entry(
            reauth_entry.data
        )

        if user_input is not None:
            default_region = user_input[CONF_REGION]
            default_username = user_input.get("username", default_username)
            default_canada_app_version = (
                user_input.get(CONF_CANADA_APP_VERSION) or default_canada_app_version
            )

            resolved_input = _resolve_region_input(user_input)
            try:
                info = await validate_input(self.hass, resolved_input)
                account = info["account"]
                new_cache = await self.hass.async_add_executor_job(account.get_raw_json)
                cached_json = await async_load_kumo_cache(self.hass)
                if cached_json:
                    _merge_cache_addresses(new_cache, cached_json)
                await async_save_kumo_cache(self.hass, new_cache)
            except InvalidDeviceToken:
                errors[CONF_DEVICE_TOKEN] = "invalid_device_token"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except ServerRejected:
                errors["base"] = "server_rejected"
            except InvalidResponse:
                errors["base"] = "invalid_response"
            except NoDevicesFound:
                errors["base"] = "no_devices"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception during reauth")
                errors["base"] = "unknown"
            else:
                updated_data = dict(reauth_entry.data)
                updated_data.pop(CONF_CANADA_APP_VERSION, None)
                updated_data.pop(CONF_DEVICE_TOKEN, None)
                updated_data.update(_build_entry_data(resolved_input))
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data=updated_data,
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_build_credentials_schema(
                default_region=default_region,
                default_username=default_username,
                default_canada_app_version=default_canada_app_version,
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle reconfiguration of KumoCloud account credentials."""
        reconfigure_entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        default_region = reconfigure_entry.data.get(CONF_REGION) or KumoRegion.US.value
        default_username = reconfigure_entry.data.get("username", "")
        default_canada_app_version = _default_canada_app_version_for_entry(
            reconfigure_entry.data
        )

        if user_input is not None:
            default_region = user_input[CONF_REGION]
            default_username = user_input.get("username", default_username)
            default_canada_app_version = (
                user_input.get(CONF_CANADA_APP_VERSION) or default_canada_app_version
            )

            resolved_input = _resolve_region_input(user_input)
            try:
                info = await validate_input(self.hass, resolved_input)
                account = info["account"]
                new_cache = await self.hass.async_add_executor_job(account.get_raw_json)
                cached_json = await async_load_kumo_cache(self.hass)
                if cached_json:
                    _merge_cache_addresses(new_cache, cached_json)
            except InvalidDeviceToken:
                errors[CONF_DEVICE_TOKEN] = "invalid_device_token"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except ServerRejected:
                errors["base"] = "server_rejected"
            except InvalidResponse:
                errors["base"] = "invalid_response"
            except NoDevicesFound:
                errors["base"] = "no_devices"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception during reconfigure")
                errors["base"] = "unknown"
            else:
                updated_data = dict(reconfigure_entry.data)
                updated_data.pop(CONF_CANADA_APP_VERSION, None)
                updated_data.pop(CONF_DEVICE_TOKEN, None)
                updated_data.update(_build_entry_data(resolved_input))
                self.kumo_cache = new_cache
                self.units = _build_unit_list(new_cache)
                if any(u["ip_address"] == "empty" for u in self.units):
                    self._reconfigure_entry = reconfigure_entry
                    self._reconfigure_data = updated_data
                    return await self.async_step_request_ips()
                await async_save_kumo_cache(self.hass, new_cache)
                return self.async_update_reload_and_abort(
                    reconfigure_entry,
                    data=updated_data,
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_build_credentials_schema(
                default_region=default_region,
                default_username=default_username,
                default_canada_app_version=default_canada_app_version,
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Get the options flow for this handler."""
        return OptionsFlowHandler()


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Handle a option flow for Kumo."""

    async def async_step_init(self, user_input=None):
        """Manage the options."""
        if user_input is not None:
            if user_input[EDIT_KEY] == EDIT_TIMEOUT:
                return await self.async_step_timeout_settings()
            if user_input[EDIT_KEY] == EDIT_UNITS:
                return await self.async_step_unit_select()

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(EDIT_KEY, default=EDIT_TIMEOUT): vol.In(
                        [EDIT_TIMEOUT, EDIT_UNITS]
                    )
                },
            ),
        )

    async def async_step_timeout_settings(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = self.config_entry.options
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_CONNECT_TIMEOUT,
                    default=float(current.get(CONF_CONNECT_TIMEOUT, 1.2)),
                ): vol.Coerce(float),
                vol.Required(
                    CONF_RESPONSE_TIMEOUT,
                    default=float(current.get(CONF_RESPONSE_TIMEOUT, 8)),
                ): vol.Coerce(float),
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=int(current.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)),
                ): vol.All(vol.Coerce(int), vol.Range(min=5, max=300)),
                vol.Required(
                    CONF_POST_COMMAND_REFRESH_DELAY,
                    default=float(
                        current.get(
                            CONF_POST_COMMAND_REFRESH_DELAY,
                            DEFAULT_POST_COMMAND_REFRESH_DELAY,
                        )
                    ),
                ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=30.0)),
            }
        )

        return self.async_show_form(step_id="timeout_settings", data_schema=data_schema)

    async def async_step_unit_select(self, user_input=None):
        """Select which indoor unit to edit."""
        kumo_cache = await async_load_kumo_cache(self.hass)

        kumo_unit_list = {}
        for serial, raw_unit in _iter_zone_units(kumo_cache):
            label = _get_unit_label(raw_unit, serial)
            kumo_unit_list[label] = raw_unit

        if user_input is not None:
            self._selected_unit_label = user_input["unit_label"]
            return await self.async_step_unit_edit()

        data_schema = vol.Schema(
            {
                vol.Required("unit_label"): vol.In(kumo_unit_list.keys()),
            }
        )

        return self.async_show_form(step_id="unit_select", data_schema=data_schema)

    async def async_step_unit_edit(self, user_input=None):
        """Edit the selected unit's IP address and credentials, pre-loading existing values."""
        kumo_cache = await async_load_kumo_cache(self.hass)
        selected_unit = {}
        for serial, raw_unit in _iter_zone_units(kumo_cache):
            if _get_unit_label(raw_unit, serial) == self._selected_unit_label:
                selected_unit = raw_unit
                break

        if user_input is not None:
            _set_unit_fields(
                kumo_cache,
                self._selected_unit_label,
                address=user_input.get("ip_address"),
                password=user_input.get("unit_password"),
                crypto_serial=user_input.get("crypto_serial"),
            )
            if kumo_cache is not None:
                await async_save_kumo_cache(self.hass, kumo_cache)
            return self.async_create_entry(
                title="", data=dict(self.config_entry.options)
            )

        plain_text = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)
        )
        data_schema = vol.Schema(
            {
                vol.Optional(
                    "ip_address",
                    default=selected_unit.get("address") or "",
                ): plain_text,
                vol.Optional(
                    "unit_password",
                    default=selected_unit.get("password") or "",
                ): plain_text,
                vol.Optional(
                    "crypto_serial",
                    default=selected_unit.get("cryptoSerial") or "",
                ): plain_text,
            }
        )

        return self.async_show_form(step_id="unit_edit", data_schema=data_schema)


class CannotConnect(exceptions.HomeAssistantError):
    """Error to indicate we cannot connect."""


class InvalidAuth(exceptions.HomeAssistantError):
    """Error to indicate there is invalid auth."""


class InvalidDeviceToken(exceptions.HomeAssistantError):
    """Error to indicate the supplied Canadian device token is malformed."""


class ServerRejected(exceptions.HomeAssistantError):
    """Error to indicate the regional server rejected the login request."""


class InvalidResponse(exceptions.HomeAssistantError):
    """Error to indicate the regional server returned an unreadable response."""


class NoDevicesFound(exceptions.HomeAssistantError):
    """Error to indicate login succeeded but returned no usable device credentials."""
