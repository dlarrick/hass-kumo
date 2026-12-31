"""Tests for the Kumo config flow."""

from unittest.mock import patch

import pytest
import requests
import voluptuous as vol
from homeassistant import config_entries, data_entry_flow
from homeassistant.core import HomeAssistant
from pykumo import CanadaAppVersion, CanadaLoginError, KumoRegion
from pytest_homeassistant.common import MockConfigEntry

from custom_components.kumo.const import (
    CONF_CANADA_APP_VERSION,
    CONF_DEVICE_TOKEN,
    CONF_REGION,
    DOMAIN,
)


async def test_user_form(hass: HomeAssistant):
    """Test we get the form."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["errors"] == {}


async def test_user_form_invalid_auth(hass: HomeAssistant):
    """Test we handle invalid auth."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with patch(
        "custom_components.kumo.config_flow.KumoCloudAccount.try_setup",
        return_value=False,
    ):
        result2 = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "username": "test-username",
                "password": "test-password",
            },
        )

    assert result2["type"] == data_entry_flow.FlowResultType.FORM
    assert result2["errors"] == {"base": "invalid_auth"}


async def test_user_form_success(hass: HomeAssistant):
    """Test we create an entry on success."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with (
        patch(
            "custom_components.kumo.config_flow.KumoCloudAccount.try_setup",
            return_value=True,
        ),
        patch(
            "custom_components.kumo.config_flow.KumoCloudAccount.get_raw_json",
            return_value=[{}, {}, {"children": []}],
        ),
        patch(
            "custom_components.kumo.async_setup_entry",
            return_value=True,
        ) as mock_setup_entry,
    ):
        result2 = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "username": "test-username",
                "password": "test-password",
            },
        )
        await hass.async_block_till_done()

    assert result2["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result2["title"] == "test-username"
    assert result2["data"] == {
        "username": "test-username",
        "password": "test-password",
        CONF_REGION: KumoRegion.US.value,
    }
    assert len(mock_setup_entry.mock_calls) == 1


async def test_user_form_defaults_region_from_ha_country(hass: HomeAssistant):
    """Test region defaults from hass.config.country and Canada fields are conditional."""
    hass.config.country = "CA"
    result_ca = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    schema_keys_ca = {k.schema: k for k in result_ca["data_schema"].schema}
    assert schema_keys_ca[CONF_REGION].default() == KumoRegion.CANADA.value
    assert isinstance(schema_keys_ca[CONF_CANADA_APP_VERSION], data_entry_flow.Optional)
    assert (
        schema_keys_ca[CONF_CANADA_APP_VERSION].default()
        == CanadaAppVersion.V2_2_0.value
    )
    assert schema_keys_ca[CONF_CANADA_APP_VERSION].visible == {
        "field": CONF_REGION,
        "value": KumoRegion.CANADA.value,
    }
    assert isinstance(schema_keys_ca[CONF_DEVICE_TOKEN], data_entry_flow.Optional)
    assert schema_keys_ca[CONF_DEVICE_TOKEN].visible == [
        {"field": CONF_REGION, "value": KumoRegion.CANADA.value},
        {
            "field": CONF_CANADA_APP_VERSION,
            "value": CanadaAppVersion.V2_28_5.value,
        },
    ]

    hass.config.country = "US"
    result_us = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    schema_keys_us = {k.schema: k for k in result_us["data_schema"].schema}
    assert schema_keys_us[CONF_REGION].default() == KumoRegion.US.value

    hass.config.country = "PR"
    result_pr = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    schema_keys_pr = {k.schema: k for k in result_pr["data_schema"].schema}
    assert schema_keys_pr[CONF_REGION].default() == KumoRegion.US.value

    hass.config.country = None
    result_none = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    schema_keys_none = {k.schema: k for k in result_none["data_schema"].schema}
    assert schema_keys_none[CONF_REGION].default() == KumoRegion.US.value

    hass.config.country = "DE"
    result_de = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    schema_keys_de = {k.schema: k for k in result_de["data_schema"].schema}
    assert schema_keys_de[CONF_REGION].default is vol.UNDEFINED

    # Failed login preserves selected region, username, and app_version without secrets
    with patch(
        "custom_components.kumo.config_flow.KumoCloudAccount"
    ) as mock_account_cls:
        mock_account = mock_account_cls.return_value
        mock_account.try_setup.return_value = False
        mock_account.last_canada_error = CanadaLoginError.INVALID_DEVICE_TOKEN
        result_err = await hass.config_entries.flow.async_configure(
            result_de["flow_id"],
            {
                CONF_REGION: KumoRegion.CANADA.value,
                "username": "traveler@example.ca",
                "password": "pw",
                CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_28_5.value,
                CONF_DEVICE_TOKEN: "deviceToken",
            },
        )
    assert result_err["type"] == data_entry_flow.FlowResultType.FORM
    assert result_err["errors"] == {CONF_DEVICE_TOKEN: "invalid_device_token"}
    err_keys = {k.schema: k for k in result_err["data_schema"].schema}
    assert err_keys[CONF_REGION].default() == KumoRegion.CANADA.value
    assert err_keys["username"].default() == "traveler@example.ca"
    assert err_keys[CONF_CANADA_APP_VERSION].default() == CanadaAppVersion.V2_28_5.value
    assert err_keys["password"].default is vol.UNDEFINED
    assert err_keys[CONF_DEVICE_TOKEN].default is vol.UNDEFINED


@pytest.mark.parametrize(
    ("app_version", "submitted_token", "expected_token"),
    [
        (CanadaAppVersion.V2_2_0.value, None, None),
        (CanadaAppVersion.V2_2_0.value, "ignored-token", None),
        (CanadaAppVersion.V2_28_5.value, None, None),
        (CanadaAppVersion.V2_28_5.value, "   ", None),
        (CanadaAppVersion.V2_28_5.value, "  tok-ca-123  ", "tok-ca-123"),
    ],
)
async def test_user_form_canada_three_valid_states(
    hass: HomeAssistant, app_version, submitted_token, expected_token
):
    """Test Canadian setup supports 2.2.0 (no token), 2.28.5 (blank), and 2.28.5 (token)."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    user_input = {
        CONF_REGION: KumoRegion.CANADA.value,
        "username": "ca@example.ca",
        "password": "ca-password",
        CONF_CANADA_APP_VERSION: app_version,
    }
    if submitted_token is not None:
        user_input[CONF_DEVICE_TOKEN] = submitted_token

    with (
        patch(
            "custom_components.kumo.config_flow.KumoCloudAccount"
        ) as mock_account_cls,
        patch(
            "custom_components.kumo.config_flow.async_load_kumo_cache",
            return_value=None,
        ),
        patch("custom_components.kumo.config_flow.async_save_kumo_cache"),
        patch("custom_components.kumo.async_setup_entry", return_value=True),
    ):
        mock_account = mock_account_cls.return_value
        mock_account.try_setup.return_value = True
        mock_account.get_raw_json.return_value = [{}, {}, {"children": []}]

        result2 = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input
        )
        await hass.async_block_till_done()

    assert result2["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    mock_account_cls.assert_called_once_with(
        "ca@example.ca",
        "ca-password",
        region=KumoRegion.CANADA.value,
        device_token=expected_token,
        canada_app_version=app_version,
    )
    expected_data = {
        "username": "ca@example.ca",
        "password": "ca-password",
        CONF_REGION: KumoRegion.CANADA.value,
        CONF_CANADA_APP_VERSION: app_version,
    }
    if expected_token is not None:
        expected_data[CONF_DEVICE_TOKEN] = expected_token
    assert result2["data"] == expected_data


@pytest.mark.parametrize(
    ("canada_error", "expected_errors"),
    [
        (
            CanadaLoginError.INVALID_DEVICE_TOKEN,
            {CONF_DEVICE_TOKEN: "invalid_device_token"},
        ),
        (CanadaLoginError.CANNOT_CONNECT, {"base": "cannot_connect"}),
        (CanadaLoginError.INVALID_AUTH, {"base": "invalid_auth"}),
        (CanadaLoginError.SERVER_REJECTED, {"base": "server_rejected"}),
        (CanadaLoginError.INVALID_RESPONSE, {"base": "invalid_response"}),
        (CanadaLoginError.NO_DEVICES, {"base": "no_devices"}),
    ],
)
async def test_user_form_canada_failure_shapes(
    hass: HomeAssistant, canada_error, expected_errors
):
    """Test every categorized Canadian login failure maps to a clean UI error."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with patch(
        "custom_components.kumo.config_flow.KumoCloudAccount"
    ) as mock_account_cls:
        mock_account = mock_account_cls.return_value
        mock_account.try_setup.return_value = False
        mock_account.last_canada_error = canada_error

        result2 = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_REGION: KumoRegion.CANADA.value,
                "username": "ca@example.ca",
                "password": "ca-password",
                CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_28_5.value,
            },
        )

    assert result2["type"] == data_entry_flow.FlowResultType.FORM
    assert result2["errors"] == expected_errors


@pytest.mark.parametrize(
    ("post_kwargs", "user_extra", "expected_errors"),
    [
        (
            {"side_effect": requests.exceptions.Timeout("timed out")},
            {CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_2_0.value},
            {"base": "cannot_connect"},
        ),
        (
            {
                "return_value": type(
                    "R",
                    (),
                    {
                        "ok": True,
                        "status_code": 302,
                        "text": "",
                        "content": b"",
                        "headers": {},
                    },
                )()
            },
            {CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_2_0.value},
            {"base": "cannot_connect"},
        ),
        (
            {
                "return_value": type(
                    "R",
                    (),
                    {
                        "ok": False,
                        "status_code": 401,
                        "text": "denied",
                        "content": b"denied",
                        "headers": {},
                    },
                )()
            },
            {CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_2_0.value},
            {"base": "invalid_auth"},
        ),
        (
            {
                "return_value": type(
                    "R",
                    (),
                    {
                        "ok": False,
                        "status_code": 500,
                        "text": "err",
                        "content": b"err",
                        "headers": {},
                    },
                )()
            },
            {CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_28_5.value},
            {"base": "server_rejected"},
        ),
        (
            {
                "return_value": type(
                    "R",
                    (),
                    {
                        "ok": True,
                        "status_code": 200,
                        "text": "<html>bad</html>",
                        "content": b"<html>bad</html>",
                        "headers": {"Content-Type": "text/html"},
                    },
                )()
            },
            {CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_2_0.value},
            {"base": "invalid_response"},
        ),
        (
            {
                "return_value": type(
                    "R",
                    (),
                    {
                        "ok": True,
                        "status_code": 200,
                        "text": "[]",
                        "content": b"[]",
                        "headers": {"Content-Type": "application/json"},
                    },
                )()
            },
            {CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_2_0.value},
            {"base": "no_devices"},
        ),
        (
            {},
            {
                CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_28_5.value,
                CONF_DEVICE_TOKEN: "deviceToken",
            },
            {CONF_DEVICE_TOKEN: "invalid_device_token"},
        ),
    ],
)
async def test_user_form_canada_end_to_end_failure_reporting(
    hass: HomeAssistant, post_kwargs, user_extra, expected_errors
):
    """End-to-end test from pykumo Canada HTTP failure shapes to ConfigFlow errors."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with patch(
        "pykumo.py_kumo_cloud_account_canada.requests.post", **post_kwargs
    ) as mock_post:
        result2 = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_REGION: KumoRegion.CANADA.value,
                "username": "ca@example.ca",
                "password": "ca-password",
                **user_extra,
            },
        )
        if not post_kwargs:
            mock_post.assert_not_called()

    assert result2["type"] == data_entry_flow.FlowResultType.FORM
    assert result2["errors"] == expected_errors


async def test_user_form_canada_success_and_request_ips(hass: HomeAssistant):
    """Test Canadian setup passes region/token and carries them through request_ips."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    ca_cache = [
        {},
        {},
        {
            "children": [
                {
                    "zoneTable": {
                        "SER_CA": {
                            "serial": "SER_CA",
                            "label": "Maple Room",
                            "address": "",
                            "mac": "aa:bb:cc:dd:ee:01",
                            "password": "cHcx",
                            "cryptoSerial": "0123456789ABCDEF01",
                        }
                    }
                }
            ]
        },
    ]

    with (
        patch(
            "custom_components.kumo.config_flow.KumoCloudAccount"
        ) as mock_account_cls,
        patch(
            "custom_components.kumo.config_flow.async_load_kumo_cache",
            return_value=None,
        ),
        patch("custom_components.kumo.config_flow.async_save_kumo_cache") as mock_save,
        patch("custom_components.kumo.async_setup_entry", return_value=True),
    ):
        mock_account = mock_account_cls.return_value
        mock_account.try_setup.return_value = True
        mock_account.get_raw_json.return_value = ca_cache

        result2 = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_REGION: KumoRegion.CANADA.value,
                "username": "ca@example.ca",
                "password": "ca-password",
                CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_28_5.value,
                CONF_DEVICE_TOKEN: "  tok-ca-123  ",
            },
        )
        assert result2["type"] == data_entry_flow.FlowResultType.FORM
        assert result2["step_id"] == "request_ips"
        # Ensure plaintext secrets are not leaked via description_placeholders
        assert not result2.get("description_placeholders")

        mock_account_cls.assert_called_once_with(
            "ca@example.ca",
            "ca-password",
            region=KumoRegion.CANADA.value,
            device_token="tok-ca-123",
            canada_app_version=CanadaAppVersion.V2_28_5.value,
        )

        result3 = await hass.config_entries.flow.async_configure(
            result2["flow_id"],
            {"Maple Room": "192.168.1.42"},
        )
        await hass.async_block_till_done()

    assert result3["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result3["data"] == {
        "username": "ca@example.ca",
        "password": "ca-password",
        CONF_REGION: KumoRegion.CANADA.value,
        CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_28_5.value,
        CONF_DEVICE_TOKEN: "tok-ca-123",
    }
    mock_save.assert_called_once()
    assert (
        ca_cache[2]["children"][0]["zoneTable"]["SER_CA"]["address"] == "192.168.1.42"
    )


async def test_dhcp_discovery(hass: HomeAssistant):
    """Test DHCP discovery."""
    from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

    discovery_info = DhcpServiceInfo(
        ip="192.168.1.100",
        macaddress="112233445566",
        hostname="kumo_device",
    )

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=discovery_info
    )

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "user"

    # Verify candidate IP was stored
    from custom_components.kumo.const import DHCP_DISCOVERED_KEY

    assert hass.data[DHCP_DISCOVERED_KEY]["112233445566"] == "192.168.1.100"

    # Verify the flow unique_id is set
    flows = hass.config_entries.flow.async_progress()
    for flow in flows:
        if flow["handler"] == DOMAIN:
            assert flow["context"]["unique_id"] == "112233445566"


async def test_dhcp_discovery_already_configured(hass: HomeAssistant):
    """Test DHCP discovery when already configured."""
    from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
    from pytest_homeassistant.common import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, data={})
    entry.add_to_hass(hass)

    discovery_info = DhcpServiceInfo(
        ip="192.168.1.101",
        macaddress="aabbccddeeff",
        hostname="kumo_device_2",
    )

    with patch(
        "homeassistant.config_entries.ConfigEntries.async_schedule_reload"
    ) as mock_reload:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=discovery_info
        )

    assert result["type"] == data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "already_configured"

    # Verify candidate IP was still stored
    from custom_components.kumo.const import DHCP_DISCOVERED_KEY

    assert hass.data[DHCP_DISCOVERED_KEY]["aabbccddeeff"] == "192.168.1.101"

    # Verify reload was scheduled
    mock_reload.assert_called_once_with(entry.entry_id)


async def test_options_flow_timeout_settings(hass: HomeAssistant):
    """Test updating timeout settings via options flow."""
    from pytest_homeassistant.common import MockConfigEntry

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"username": "u", "password": "p"},
        options={"connect_timeout": 2.0, "response_timeout": 10.0},
    )
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "init"

    result2 = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"edit_selection": "Timeouts"}
    )
    assert result2["type"] == data_entry_flow.FlowResultType.FORM
    assert result2["step_id"] == "timeout_settings"

    result3 = await hass.config_entries.options.async_configure(
        result2["flow_id"],
        user_input={
            "connect_timeout": 3.0,
            "response_timeout": 12.0,
            "scan_interval": 45,
            "post_command_refresh_delay": 1.5,
        },
    )
    assert result3["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result3["data"] == {
        "connect_timeout": 3.0,
        "response_timeout": 12.0,
        "scan_interval": 45,
        "post_command_refresh_delay": 1.5,
    }


async def test_options_flow_unit_select_preserves_options(hass: HomeAssistant):
    """Test editing a unit IP via options flow preserves existing options."""
    from pytest_homeassistant.common import MockConfigEntry

    existing_options = {
        "connect_timeout": 2.5,
        "response_timeout": 9.0,
        "scan_interval": 30,
        "post_command_refresh_delay": 1.0,
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"username": "u", "password": "p"},
        options=existing_options,
    )
    entry.add_to_hass(hass)

    kumo_cache = [
        {},
        {},
        {
            "children": [
                {
                    "zoneTable": {
                        "SERIAL1": {
                            "label": "Living Room",
                            "address": "192.168.1.10",
                            "password": "old-b64-password",
                            "cryptoSerial": "0011223344",
                        }
                    }
                }
            ]
        },
    ]

    with (
        patch(
            "custom_components.kumo.config_flow.async_load_kumo_cache",
            return_value=kumo_cache,
        ),
        patch("custom_components.kumo.config_flow.async_save_kumo_cache") as mock_save,
    ):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result2 = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"edit_selection": "Unit Settings"}
        )
        assert result2["type"] == data_entry_flow.FlowResultType.FORM
        assert result2["step_id"] == "unit_select"

        result3 = await hass.config_entries.options.async_configure(
            result2["flow_id"],
            user_input={"unit_label": "Living Room"},
        )
        assert result3["type"] == data_entry_flow.FlowResultType.FORM
        assert result3["step_id"] == "unit_edit"

        # Verify existing values are pre-loaded as defaults
        schema_defaults = {k.schema: k.default() for k in result3["data_schema"].schema}
        assert schema_defaults == {
            "ip_address": "192.168.1.10",
            "unit_password": "old-b64-password",
            "crypto_serial": "0011223344",
        }

        result4 = await hass.config_entries.options.async_configure(
            result3["flow_id"],
            user_input={
                "ip_address": "192.168.1.20",
                "unit_password": "new-b64-password",
                "crypto_serial": "deadbeef01",
            },
        )

    assert result4["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result4["data"] == existing_options
    mock_save.assert_called_once()
    unit = kumo_cache[2]["children"][0]["zoneTable"]["SERIAL1"]
    assert unit["address"] == "192.168.1.20"
    assert unit["password"] == "new-b64-password"
    assert unit["cryptoSerial"] == "deadbeef01"


async def test_reauth_flow(hass: HomeAssistant):
    """Test reauth flow updates credentials and reloads the entry."""
    from pytest_homeassistant.common import MockConfigEntry

    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        data={"username": "old-user", "password": "old-password"},
    )
    entry.add_to_hass(hass)

    result = await entry.start_reauth_flow(hass)
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    with (
        patch(
            "custom_components.kumo.config_flow.KumoCloudAccount.try_setup",
            return_value=True,
        ),
        patch(
            "custom_components.kumo.config_flow.KumoCloudAccount.get_raw_json",
            return_value=[{}, {}, {"children": []}],
        ),
        patch("custom_components.kumo.config_flow.async_save_kumo_cache") as mock_save,
        patch(
            "custom_components.kumo.async_setup_entry",
            return_value=True,
        ),
    ):
        result2 = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={"username": "new-user", "password": "new-password"},
        )
        await hass.async_block_till_done()

    assert result2["type"] == data_entry_flow.FlowResultType.ABORT
    assert result2["reason"] == "reauth_successful"
    assert entry.data["username"] == "new-user"
    assert entry.data["password"] == "new-password"
    mock_save.assert_called_once()


async def test_reconfigure_flow(hass: HomeAssistant):
    """Test reconfigure flow updates credentials and merges cached addresses."""
    from pytest_homeassistant.common import MockConfigEntry

    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        data={"username": "old-user", "password": "old-password"},
    )
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    new_cache = [{}, {}, {"children": [{"zoneTable": {"S1": {"address": ""}}}]}]
    old_cache = [{}, {}, {"children": [{"zoneTable": {"S1": {"address": "1.2.3.4"}}}]}]

    with (
        patch(
            "custom_components.kumo.config_flow.KumoCloudAccount.try_setup",
            return_value=True,
        ),
        patch(
            "custom_components.kumo.config_flow.KumoCloudAccount.get_raw_json",
            return_value=new_cache,
        ),
        patch(
            "custom_components.kumo.config_flow.async_load_kumo_cache",
            return_value=old_cache,
        ),
        patch("custom_components.kumo.config_flow.async_save_kumo_cache") as mock_save,
        patch(
            "custom_components.kumo.async_setup_entry",
            return_value=True,
        ),
    ):
        result2 = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={"username": "new-user", "password": "new-password"},
        )
        await hass.async_block_till_done()

    assert result2["type"] == data_entry_flow.FlowResultType.ABORT
    assert result2["reason"] == "reconfigure_successful"
    assert entry.data["username"] == "new-user"
    assert entry.data["password"] == "new-password"
    assert entry.data[CONF_REGION] == KumoRegion.US.value
    mock_save.assert_called_once()
    assert new_cache[2]["children"][0]["zoneTable"]["S1"]["address"] == "1.2.3.4"


async def test_reauth_flow_canada_omits_blank_token_and_switch_to_us_clears(
    hass: HomeAssistant,
):
    """Test Canadian reauth infers 2.28.5 for legacy token entries, omits blank token, and clears on US."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        data={
            "username": "ca@example.ca",
            "password": "old-password",
            CONF_REGION: KumoRegion.CANADA.value,
            CONF_DEVICE_TOKEN: "old-token",
        },
    )
    entry.add_to_hass(hass)

    result = await entry.start_reauth_flow(hass)
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    schema_keys = {k.schema: k for k in result["data_schema"].schema}
    assert schema_keys[CONF_REGION].default() == KumoRegion.CANADA.value
    # Legacy 1.1.0b1 entry with saved token defaults dropdown to 2.28.5
    assert (
        schema_keys[CONF_CANADA_APP_VERSION].default() == CanadaAppVersion.V2_28_5.value
    )
    # Secrets must NOT be pre-filled in schema defaults
    assert schema_keys["password"].default is vol.UNDEFINED
    assert schema_keys[CONF_DEVICE_TOKEN].default is vol.UNDEFINED
    assert isinstance(schema_keys[CONF_DEVICE_TOKEN], data_entry_flow.Optional)

    # 1) Leaving device_token blank omits token completely (does not reuse old token)
    new_cache = [{}, {}, {"children": [{"zoneTable": {"S1": {"address": ""}}}]}]
    old_cache = [{}, {}, {"children": [{"zoneTable": {"S1": {"address": "1.2.3.4"}}}]}]
    with (
        patch(
            "custom_components.kumo.config_flow.KumoCloudAccount"
        ) as mock_account_cls,
        patch(
            "custom_components.kumo.config_flow.async_load_kumo_cache",
            return_value=old_cache,
        ),
        patch("custom_components.kumo.config_flow.async_save_kumo_cache") as mock_save,
        patch("custom_components.kumo.async_setup_entry", return_value=True),
    ):
        mock_account = mock_account_cls.return_value
        mock_account.try_setup.return_value = True
        mock_account.get_raw_json.return_value = new_cache

        result2 = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                CONF_REGION: KumoRegion.CANADA.value,
                "username": "ca@example.ca",
                "password": "new-password",
                CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_28_5.value,
            },
        )
        await hass.async_block_till_done()

    assert result2["type"] == data_entry_flow.FlowResultType.ABORT
    assert result2["reason"] == "reauth_successful"
    mock_account_cls.assert_called_once_with(
        "ca@example.ca",
        "new-password",
        region=KumoRegion.CANADA.value,
        device_token=None,
        canada_app_version=CanadaAppVersion.V2_28_5.value,
    )
    assert entry.data[CONF_CANADA_APP_VERSION] == CanadaAppVersion.V2_28_5.value
    assert CONF_DEVICE_TOKEN not in entry.data
    mock_save.assert_called_once()
    assert new_cache[2]["children"][0]["zoneTable"]["S1"]["address"] == "1.2.3.4"

    # 2) Switching from Canada to US clears canada_app_version and device_token
    result3 = await entry.start_reauth_flow(hass)
    with (
        patch(
            "custom_components.kumo.config_flow.KumoCloudAccount"
        ) as mock_account_cls2,
        patch("custom_components.kumo.config_flow.async_save_kumo_cache"),
        patch("custom_components.kumo.async_setup_entry", return_value=True),
    ):
        mock_account2 = mock_account_cls2.return_value
        mock_account2.try_setup.return_value = True
        mock_account2.get_raw_json.return_value = [{}, {}, {"children": []}]

        result4 = await hass.config_entries.flow.async_configure(
            result3["flow_id"],
            user_input={
                CONF_REGION: KumoRegion.US.value,
                "username": "us@example.com",
                "password": "us-password",
            },
        )
        await hass.async_block_till_done()

    assert result4["type"] == data_entry_flow.FlowResultType.ABORT
    assert result4["reason"] == "reauth_successful"
    mock_account_cls2.assert_called_once_with(
        "us@example.com",
        "us-password",
        region=KumoRegion.US.value,
        device_token=None,
        canada_app_version=None,
    )
    assert entry.data[CONF_REGION] == KumoRegion.US.value
    assert CONF_CANADA_APP_VERSION not in entry.data
    assert CONF_DEVICE_TOKEN not in entry.data


async def test_reconfigure_flow_canada_missing_ip_chains_request_ips(
    hass: HomeAssistant,
):
    """Test Canadian reconfigure switching to 2.2.0 clears saved token and prompts for missing IP."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        data={
            "username": "ca@example.ca",
            "password": "old-password",
            CONF_REGION: KumoRegion.CANADA.value,
            CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_28_5.value,
            CONF_DEVICE_TOKEN: "saved-token",
        },
    )
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    schema_keys = {k.schema: k for k in result["data_schema"].schema}
    assert (
        schema_keys[CONF_CANADA_APP_VERSION].default() == CanadaAppVersion.V2_28_5.value
    )
    assert schema_keys["password"].default is vol.UNDEFINED
    assert schema_keys[CONF_DEVICE_TOKEN].default is vol.UNDEFINED

    new_cache = [
        {},
        {},
        {
            "children": [
                {
                    "zoneTable": {
                        "SER_NEW": {
                            "serial": "SER_NEW",
                            "label": "Sunroom",
                            "address": "",
                            "mac": "aa:bb:cc:dd:ee:09",
                            "password": "cHcx",
                            "cryptoSerial": "0123456789ABCDEF01",
                        }
                    }
                }
            ]
        },
    ]

    with (
        patch(
            "custom_components.kumo.config_flow.KumoCloudAccount"
        ) as mock_account_cls,
        patch(
            "custom_components.kumo.config_flow.async_load_kumo_cache",
            return_value=None,
        ),
        patch("custom_components.kumo.config_flow.async_save_kumo_cache") as mock_save,
        patch("custom_components.kumo.async_setup_entry", return_value=True),
    ):
        mock_account = mock_account_cls.return_value
        mock_account.try_setup.return_value = True
        mock_account.get_raw_json.return_value = new_cache

        result2 = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                CONF_REGION: KumoRegion.CANADA.value,
                "username": "ca@example.ca",
                "password": "new-password",
                CONF_CANADA_APP_VERSION: CanadaAppVersion.V2_2_0.value,
            },
        )
        assert result2["type"] == data_entry_flow.FlowResultType.FORM
        assert result2["step_id"] == "request_ips"
        assert not result2.get("description_placeholders")

        mock_account_cls.assert_called_once_with(
            "ca@example.ca",
            "new-password",
            region=KumoRegion.CANADA.value,
            device_token=None,
            canada_app_version=CanadaAppVersion.V2_2_0.value,
        )

        result3 = await hass.config_entries.flow.async_configure(
            result2["flow_id"],
            user_input={"Sunroom": "192.168.2.99"},
        )
        await hass.async_block_till_done()

    assert result3["type"] == data_entry_flow.FlowResultType.ABORT
    assert result3["reason"] == "reconfigure_successful"
    assert entry.data[CONF_REGION] == KumoRegion.CANADA.value
    assert entry.data[CONF_CANADA_APP_VERSION] == CanadaAppVersion.V2_2_0.value
    assert CONF_DEVICE_TOKEN not in entry.data
    mock_save.assert_called_once()
    assert (
        new_cache[2]["children"][0]["zoneTable"]["SER_NEW"]["address"] == "192.168.2.99"
    )
