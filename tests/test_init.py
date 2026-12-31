"""Tests for Kumo setup resilience, runtime_data, and coordinator updates."""

from unittest.mock import MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pykumo import CanadaAppVersion, KumoRegion
from pytest_homeassistant.common import MockConfigEntry

from custom_components.kumo import KumoRuntimeData
from custom_components.kumo.climate import KumoThermostat
from custom_components.kumo.const import (
    CONF_CANADA_APP_VERSION,
    CONF_DEVICE_TOKEN,
    CONF_REGION,
    DOMAIN,
)
from custom_components.kumo.coordinator import KumoDataUpdateCoordinator


async def test_setup_network_error_triggers_retry(hass: HomeAssistant):
    """Test that ConnectionError during setup raises ConfigEntryNotReady (SETUP_RETRY)."""
    with patch(
        "pykumo.KumoCloudAccount.try_setup",
        side_effect=ConnectionError("cloud unreachable"),
    ):
        entry = MockConfigEntry(domain=DOMAIN, data={"username": "u", "password": "p"})
        entry.add_to_hass(hass)
        assert not await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_failure_triggers_retry(hass: HomeAssistant):
    """Test that try_setup returning False raises ConfigEntryNotReady (SETUP_RETRY)."""
    with patch("pykumo.KumoCloudAccount.try_setup", return_value=False):
        entry = MockConfigEntry(domain=DOMAIN, data={"username": "u", "password": "p"})
        entry.add_to_hass(hass)
        assert not await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_runtime_data_and_unload(hass: HomeAssistant):
    """Test that entry.runtime_data is populated on setup and entry unloads cleanly."""
    with (
        patch("pykumo.KumoCloudAccount.try_setup", return_value=True),
        patch(
            "pykumo.KumoCloudAccount.get_raw_json",
            return_value=[{}, {}, {"children": []}],
        ),
        patch("pykumo.KumoCloudAccount.make_pykumos", return_value={}),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_forward_entry_setups",
            return_value=True,
        ),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_unload_platforms",
            return_value=True,
        ),
    ):
        entry = MockConfigEntry(domain=DOMAIN, data={"username": "u", "password": "p"})
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert isinstance(entry.runtime_data, KumoRuntimeData)
        assert entry.runtime_data.coordinators == {}

        assert await hass.config_entries.async_unload(entry.entry_id)
        assert entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.parametrize(
    ("entry_data", "expected_region", "expected_token", "expected_app_version"),
    [
        ({"username": "us@example.com", "password": "p"}, KumoRegion.US, None, None),
        (
            {
                "username": "ca@example.ca",
                "password": "p",
                CONF_REGION: KumoRegion.CANADA.value,
                CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_2_0.value,
            },
            KumoRegion.CANADA,
            None,
            CanadaAppVersion.V2_2_0.value,
        ),
        (
            {
                "username": "ca@example.ca",
                "password": "p",
                CONF_REGION: KumoRegion.CANADA.value,
                CONF_DEVICE_TOKEN: "tok-ca",
            },
            KumoRegion.CANADA,
            "tok-ca",
            None,
        ),
        (
            {
                "username": "ca@example.ca",
                "password": "p",
                CONF_REGION: KumoRegion.CANADA.value,
                CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_28_5.value,
                CONF_DEVICE_TOKEN: "tok-ca",
            },
            KumoRegion.CANADA,
            "tok-ca",
            CanadaAppVersion.V2_28_5.value,
        ),
    ],
)
async def test_setup_passes_region_and_device_token(
    hass: HomeAssistant,
    entry_data,
    expected_region,
    expected_token,
    expected_app_version,
):
    """Test legacy entries default to US and Canadian entries forward region/app_version/token."""
    with (
        patch("custom_components.kumo.pykumo.KumoCloudAccount") as mock_account_cls,
        patch(
            "homeassistant.config_entries.ConfigEntries.async_forward_entry_setups",
            return_value=True,
        ),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_unload_platforms",
            return_value=True,
        ),
    ):
        mock_account = mock_account_cls.return_value
        mock_account.try_setup.return_value = True
        mock_account.get_raw_json.return_value = [{}, {}, {"children": []}]
        mock_account.make_pykumos.return_value = {}
        mock_account.get_unreachable_units.return_value = {}

        entry = MockConfigEntry(domain=DOMAIN, data=entry_data)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        mock_account_cls.assert_called_once_with(
            entry_data["username"],
            entry_data["password"],
            kumo_dict=None,
            region=expected_region,
            device_token=expected_token,
            canada_app_version=expected_app_version,
        )
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    "entry_data",
    [
        {"username": "us@example.com", "password": "p"},
        {
            "username": "ca@example.ca",
            "password": "p",
            CONF_REGION: KumoRegion.CANADA.value,
            CONF_DEVICE_TOKEN: "tok-ca",
        },
    ],
)
async def test_setup_with_valid_local_cache_skips_cloud(
    hass: HomeAssistant, entry_data
):
    """Test steady-state local cache startup never contacts US or Canadian cloud."""
    cached_dict = [
        {},
        {},
        {
            "children": [
                {
                    "zoneTable": {
                        "SERIAL1": {
                            "serial": "SERIAL1",
                            "label": "Living Room",
                            "address": "192.168.1.50",
                            "password": "cHcx",
                            "cryptoSerial": "0123456789ABCDEF01",
                            "mac": "aa:bb:cc:dd:ee:01",
                            "unitType": "ductless",
                        }
                    }
                }
            ]
        },
    ]

    with (
        patch(
            "custom_components.kumo.async_load_kumo_cache",
            return_value=cached_dict,
        ),
        patch("custom_components.kumo.async_save_kumo_cache"),
        patch("pykumo.py_kumo_cloud_account.KumoCloudV3") as mock_v3,
        patch("pykumo.py_kumo_cloud_account.KumoCloudCanadaV2") as mock_canada,
        patch("pykumo.py_kumo_cloud_account.probe_ip", return_value=True),
        patch("pykumo.KumoCloudAccount.make_pykumos", return_value={}),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_forward_entry_setups",
            return_value=True,
        ),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_unload_platforms",
            return_value=True,
        ),
    ):
        entry = MockConfigEntry(domain=DOMAIN, data=entry_data)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        mock_v3.assert_not_called()
        mock_canada.assert_not_called()
        await hass.config_entries.async_unload(entry.entry_id)


async def test_climate_handle_coordinator_update(hass: HomeAssistant):
    """Test KumoThermostat refreshes cached state on _handle_coordinator_update."""
    device = MagicMock()
    device.get_serial.return_value = "SERIAL1"
    device.get_name.return_value = "Living Room"
    device.has_profile.return_value = False
    device.get_current_temperature.return_value = 21.5
    device.get_mode.return_value = "heat"
    device.get_heat_setpoint.return_value = 22.0
    device.get_cool_setpoint.return_value = 25.0
    device.get_fan_speed.return_value = "auto"
    device.get_vane_direction.return_value = "auto"
    device.get_current_humidity.return_value = 45
    device.get_sensor_battery.return_value = None
    device.get_filter_dirty.return_value = False
    device.get_defrost.return_value = False
    device.get_wifi_rssi.return_value = -55
    device.get_sensor_rssi.return_value = None
    device.get_runstate.return_value = "normal"

    coordinator = KumoDataUpdateCoordinator(hass, device)
    coordinator._available = True
    entity = KumoThermostat(coordinator)
    entity.hass = hass
    entity.async_write_ha_state = MagicMock()

    entity._handle_coordinator_update()

    assert entity.native_current_temperature == 21.5
    assert entity.native_target_temperature == 22.0
    assert entity.current_humidity == 45
    assert entity.runstate == "normal"
    entity.async_write_ha_state.assert_called_once()
