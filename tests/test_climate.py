"""Tests for KumoThermostat hvac_action and external room temperature injection."""

from unittest.mock import MagicMock, patch

import pytest
from homeassistant.components.climate.const import HVACAction, HVACMode
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM

from custom_components.kumo.climate import KumoThermostat
from custom_components.kumo.coordinator import KumoDataUpdateCoordinator


def _make_mock_device(
    *,
    mode: str = "heat",
    standby: bool = False,
    room_temp: float | None = 18.5,
    sp_heat: float | None = 18.5,
    sp_cool: float | None = 24.0,
) -> MagicMock:
    device = MagicMock()
    device.get_serial.return_value = "SERIAL1"
    device.get_name.return_value = "Kitchen"
    device.has_profile.return_value = False
    device.get_mode.return_value = mode
    device.get_standby.return_value = standby
    device.get_current_temperature.return_value = room_temp
    device.get_heat_setpoint.return_value = sp_heat
    device.get_cool_setpoint.return_value = sp_cool
    device.get_current_humidity.return_value = None
    device.get_fan_speed.return_value = "auto"
    device.get_vane_direction.return_value = "auto"
    device.get_sensor_battery.return_value = None
    device.get_filter_dirty.return_value = False
    device.get_defrost.return_value = False
    device.get_wifi_rssi.return_value = -50
    device.get_sensor_rssi.return_value = None
    device.get_runstate.return_value = "normal"
    device.get_temp_source.return_value = "api"
    device.get_active_thermistor.return_value = "api"
    return device


def _make_thermostat(
    hass: HomeAssistant,
    device: MagicMock,
    *,
    fahrenheit: bool = False,
) -> KumoThermostat:
    hass.config.units = US_CUSTOMARY_SYSTEM if fahrenheit else METRIC_SYSTEM
    coordinator = KumoDataUpdateCoordinator(hass, device)
    coordinator._update_availability(True)
    entity = KumoThermostat(coordinator)
    entity.hass = hass
    entity._refresh_state()
    return entity


async def test_hvac_action_basic_modes_and_standby(hass: HomeAssistant):
    """Test OFF, FAN_ONLY, DRY, and standby=True."""
    for mode, expected in [
        ("off", HVACAction.OFF),
        ("vent", HVACAction.FAN),
        ("dry", HVACAction.DRYING),
    ]:
        entity = _make_thermostat(hass, _make_mock_device(mode=mode))
        assert entity.hvac_action == expected

    # Standby overrides calling heuristic in active modes
    entity = _make_thermostat(
        hass,
        _make_mock_device(mode="heat", standby=True, room_temp=16.0, sp_heat=22.0),
    )
    assert entity.hvac_action == HVACAction.IDLE


@pytest.mark.parametrize(
    ("room_temp", "sp_heat", "expected"),
    [
        (18.0, 18.5, HVACAction.HEATING),
        (18.5, 18.5, HVACAction.HEATING),
        (18.7, 18.5, HVACAction.HEATING),  # +0.2 C < 0.3 C buffer
        (18.8, 18.5, HVACAction.IDLE),  # +0.3 C clears buffer
        (19.0, 18.5, HVACAction.IDLE),
        (None, 18.5, HVACAction.HEATING),  # unknown temp falls back to mode
    ],
)
async def test_hvac_action_heat_celsius_buffer(
    hass: HomeAssistant, room_temp, sp_heat, expected
):
    """Test heat mode plateau buffer in Celsius."""
    entity = _make_thermostat(
        hass,
        _make_mock_device(mode="heat", room_temp=room_temp, sp_heat=sp_heat),
    )
    assert entity.hvac_mode == HVACMode.HEAT
    assert entity.hvac_action == expected


@pytest.mark.parametrize(
    ("room_temp", "sp_cool", "expected"),
    [
        (25.0, 24.0, HVACAction.COOLING),
        (24.0, 24.0, HVACAction.COOLING),
        (23.8, 24.0, HVACAction.COOLING),  # -0.2 C > -0.3 C buffer
        (23.7, 24.0, HVACAction.IDLE),  # -0.3 C clears buffer
        (23.5, 24.0, HVACAction.IDLE),
        (None, 24.0, HVACAction.COOLING),
    ],
)
async def test_hvac_action_cool_celsius_buffer(
    hass: HomeAssistant, room_temp, sp_cool, expected
):
    """Test cool mode plateau buffer in Celsius."""
    entity = _make_thermostat(
        hass,
        _make_mock_device(mode="cool", room_temp=room_temp, sp_cool=sp_cool),
    )
    assert entity.hvac_mode == HVACMode.COOL
    assert entity.hvac_action == expected


@pytest.mark.parametrize(
    ("room_temp", "expected"),
    [
        (19.0, HVACAction.HEATING),
        (20.2, HVACAction.HEATING),  # 20.0 + 0.2 < 20.3
        (20.3, HVACAction.IDLE),
        (22.0, HVACAction.IDLE),
        (23.7, HVACAction.IDLE),
        (23.8, HVACAction.COOLING),  # 24.0 - 0.2 > 23.7
        (25.0, HVACAction.COOLING),
    ],
)
async def test_hvac_action_heat_cool_dual_setpoint(
    hass: HomeAssistant, room_temp, expected
):
    """Test dual-setpoint (auto) mode uses raw Celsius setpoints."""
    entity = _make_thermostat(
        hass,
        _make_mock_device(mode="auto", room_temp=room_temp, sp_heat=20.0, sp_cool=24.0),
    )
    assert entity.hvac_mode == HVACMode.HEAT_COOL
    assert entity.hvac_action == expected


async def test_hvac_action_fahrenheit_avoids_lookup_skew(hass: HomeAssistant):
    """Fahrenheit display rounding/lookup must not skew hvac_action comparisons.

    With spHeat=18.5 C (66 F in Mitsubishi's lookup table) and an injected
    roomTemp=18.8 C (66 F via standard rounding), both display as 66 F, yet in
    Celsius roomTemp has cleared the 0.3 C buffer and must report IDLE.
    """
    heat_entity = _make_thermostat(
        hass,
        _make_mock_device(mode="heat", room_temp=18.8, sp_heat=18.5),
        fahrenheit=True,
    )
    assert heat_entity.native_current_temperature == 66
    assert heat_entity.native_target_temperature == 66
    assert heat_entity.hvac_action == HVACAction.IDLE

    # Symmetrically for cool: spCool=21.0 C (69 F lookup), roomTemp=20.7 C (69 F rounded)
    cool_entity = _make_thermostat(
        hass,
        _make_mock_device(mode="cool", room_temp=20.7, sp_cool=21.0),
        fahrenheit=True,
    )
    assert cool_entity.native_current_temperature == 69
    assert cool_entity.native_target_temperature == 69
    assert cool_entity.hvac_action == HVACAction.IDLE


async def test_set_room_temperature_converts_and_schedules_refresh(
    hass: HomeAssistant,
):
    """set_room_temperature converts from HA's unit and schedules a coordinator refresh."""
    device = _make_mock_device()
    device.set_injected_room_temp.return_value = {"r": {}}
    entity = _make_thermostat(hass, device, fahrenheit=True)

    with patch.object(entity, "_schedule_refresh") as mock_refresh:
        await entity.async_set_room_temperature(65.1)

    # (65.1 - 32) * 5 / 9 = 18.388... -> 18.4 C
    device.set_injected_room_temp.assert_called_once_with(18.4)
    mock_refresh.assert_called_once()


async def test_set_room_temperature_out_of_range(hass: HomeAssistant):
    """Out-of-range injected temperatures raise ServiceValidationError."""
    device = _make_mock_device()
    entity = _make_thermostat(hass, device, fahrenheit=False)

    with pytest.raises(ServiceValidationError):
        await entity.async_set_room_temperature(45.0)
    device.set_injected_room_temp.assert_not_called()
