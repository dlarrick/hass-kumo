"""HomeAssistant climate component for KumoCloud connected HVAC units."""

import asyncio
import logging
import pprint

import voluptuous as vol
from homeassistant.components.climate import ClimateEntity
from homeassistant.exceptions import ConfigEntryNotReady, ServiceValidationError

from . import KumoConfigEntry
from .coordinator import KumoDataUpdateCoordinator
from .entity import CoordinatedKumoEntity
from .last_hvac_mode import get_last_hvac_mode, set_last_hvac_mode_value
from .temperature import c_to_f, f_to_c

from homeassistant.components.climate.const import (
    ATTR_HVAC_MODE,
    ATTR_TARGET_TEMP_HIGH,
    ATTR_TARGET_TEMP_LOW,
    HVACAction,
    HVACMode,
    ClimateEntityFeature,
)
from homeassistant.const import ATTR_BATTERY_LEVEL, ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_platform

_LOGGER = logging.getLogger(__name__)

ATTR_FILTER_DIRTY = "filter_dirty"
ATTR_DEFROST = "defrost"
ATTR_RSSI = "rssi"
ATTR_SENSOR_RSSI = "sensor_rssi"
ATTR_RUNSTATE = "runstate"
ATTR_TEMP_SOURCE = "temp_source"
ATTR_ACTIVE_THERMISTOR = "active_thermistor"

SERVICE_SET_TEMP_SOURCE = "set_temp_source"
SERVICE_SET_ROOM_TEMPERATURE = "set_room_temperature"
# Plausible room temperatures, in Celsius, for set_room_temperature.
ROOM_TEMP_MIN_C = -10
ROOM_TEMP_MAX_C = 40
# Sources pykumo accepts. "api" makes the unit regulate on a temperature sent with
# set_room_temperature.
TEMP_SOURCES = [
    "api",
    "returnair",
    "remote",
    "sensor0",
    "sensor1",
    "sensor2",
    "sensor3",
]

KUMO_STATE_AUTO = "auto"
KUMO_STATE_AUTO_COOL = "autoCool"
KUMO_STATE_AUTO_HEAT = "autoHeat"
KUMO_STATE_COOL = "cool"
KUMO_STATE_HEAT = "heat"
KUMO_STATE_DRY = "dry"
KUMO_STATE_VENT = "vent"
KUMO_STATE_OFF = "off"

HA_STATE_TO_KUMO = {
    HVACMode.HEAT_COOL: KUMO_STATE_AUTO,
    HVACMode.COOL: KUMO_STATE_COOL,
    HVACMode.HEAT: KUMO_STATE_HEAT,
    HVACMode.DRY: KUMO_STATE_DRY,
    HVACMode.FAN_ONLY: KUMO_STATE_VENT,
    HVACMode.OFF: KUMO_STATE_OFF,
}
KUMO_STATE_TO_HA = {
    KUMO_STATE_AUTO: HVACMode.HEAT_COOL,
    KUMO_STATE_AUTO_COOL: HVACMode.HEAT_COOL,
    KUMO_STATE_AUTO_HEAT: HVACMode.HEAT_COOL,
    KUMO_STATE_COOL: HVACMode.COOL,
    KUMO_STATE_HEAT: HVACMode.HEAT,
    KUMO_STATE_DRY: HVACMode.DRY,
    KUMO_STATE_VENT: HVACMode.FAN_ONLY,
    KUMO_STATE_OFF: HVACMode.OFF,
}
KUMO_STATE_TO_HA_ACTION = {
    KUMO_STATE_AUTO: HVACAction.IDLE,
    KUMO_STATE_AUTO_COOL: HVACAction.COOLING,
    KUMO_STATE_AUTO_HEAT: HVACAction.HEATING,
    KUMO_STATE_COOL: HVACAction.COOLING,
    KUMO_STATE_HEAT: HVACAction.HEATING,
    KUMO_STATE_DRY: HVACAction.DRYING,
    KUMO_STATE_VENT: HVACAction.FAN,
    KUMO_STATE_OFF: HVACAction.OFF,
}


async def async_setup_entry(
    hass: HomeAssistant, entry: KumoConfigEntry, async_add_entities
):
    """Set up the Kumo thermostats."""
    account = entry.runtime_data.settings.get_account()
    coordinators = entry.runtime_data.coordinators

    entities = []
    indoor_unit_serials = await hass.async_add_executor_job(account.get_indoor_units)
    for serial in indoor_unit_serials:
        coordinator = coordinators[serial]
        entities.append(KumoThermostat(coordinator))
        _LOGGER.debug("Adding entity: %s", coordinator.get_device().get_name())
    if not entities:
        raise ConfigEntryNotReady("Kumo integration found no indoor units")
    async_add_entities(entities)

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        SERVICE_SET_TEMP_SOURCE,
        {vol.Required("source"): vol.In(TEMP_SOURCES)},
        "async_set_temp_source",
    )
    platform.async_register_entity_service(
        SERVICE_SET_ROOM_TEMPERATURE,
        {
            vol.Required("temperature"): vol.Coerce(float),
        },
        "async_set_room_temperature",
    )


MAINTENANCE_BUFFER_C = 0.3


class KumoThermostat(CoordinatedKumoEntity, ClimateEntity):
    """Representation of a Kumo Thermostat device."""

    _attr_name = None

    _update_properties = [
        "current_humidity",
        "hvac_mode",
        "fan_mode",
        "swing_mode",
        "current_temperature",
        "target_temperature",
        "target_temperature_high",
        "target_temperature_low",
        "battery_percent",
        "filter_dirty",
        "defrost",
        "rssi",
        "sensor_rssi",
        "runstate",
    ]

    def __init__(self, coordinator: KumoDataUpdateCoordinator):
        """Initialize the thermostat."""

        super().__init__(coordinator)
        self._name = self._pykumo.get_name()
        self._target_temperature = None
        self._target_temperature_low = None
        self._target_temperature_high = None
        self._current_humidity = None
        self._hvac_mode = None
        self._fan_mode = None
        self._swing_mode = None
        self._current_temperature = None
        self._battery_percent = None
        self._filter_dirty = None
        self._defrost = None
        self._rssi = None
        self._sensor_rssi = None
        self._runstate = None
        self._pending_refresh_task: asyncio.Task | None = None
        # Initialise to safe defaults; _refresh_capabilities() will populate
        # properly once the unit profile is available (either now at startup
        # if the adapter is online, or after the first successful poll).
        self._hvac_modes: list = [HVACMode.OFF, HVACMode.COOL]
        self._fan_modes: list = []
        self._swing_modes: list = []
        self._supported_features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.TURN_ON
        )
        self._refresh_capabilities()
        for prop in KumoThermostat._update_properties:
            try:
                setattr(self, f"_{prop}", None)
            except AttributeError as err:
                _LOGGER.debug(
                    "Kumo %s: Initializing attr %s error: %s",
                    self._name,
                    prop,
                    str(err),
                )

    def _refresh_capabilities(self) -> None:
        """Recompute HVAC/fan/swing mode lists from the current pykumo profile.

        This is called both at __init__ time and after every coordinator update.

        All capability derivation is gated on the pykumo profile being
        non-empty.  pykumo initialises ``_profile`` to ``{}`` and only
        populates it after a successful poll.  Reading capabilities from an
        empty profile produces misleading defaults (e.g. ``get_fan_speeds()``
        falls back to a hard-coded 5-item list when ``numberOfFanSpeeds`` is
        absent, so ``if fan_speeds:`` does not guard against it).  Skipping
        capability derivation entirely when the profile is empty means the
        entity keeps its safe init defaults ([OFF, COOL], no fan/swing lists)
        until the first real poll arrives.

        Once the profile is populated the upgrade-only strategy for hvac_modes
        ensures modes are only ever added, never removed.  A transient poll
        failure (which leaves pykumo's _profile unchanged) cannot strip a
        capability that was already confirmed.  fan_modes and swing_modes are
        updated from the live profile only when the returned list is non-empty;
        a transient empty read therefore never clobbers a previously confirmed
        list, consistent with the upgrade-only philosophy.
        """
        # Skip until the unit profile has been populated by a successful poll.
        # pykumo sets _profile = {} at init and populates it after the first
        # successful update_status() call.  Without this guard, get_fan_speeds()
        # (and the has_*() helpers) return hard-coded defaults that would be
        # cached as if they came from the real hardware.
        if not self._pykumo.has_profile():
            _LOGGER.debug(
                "Kumo %s: profile not yet populated, skipping capability refresh",
                self._name,
            )
            return

        # --- fan / swing: overwrite from current (real) profile ---
        fan_speeds = self._pykumo.get_fan_speeds()
        if fan_speeds:
            self._fan_modes = fan_speeds
        vane_dirs = self._pykumo.get_vane_directions()
        if vane_dirs:
            self._swing_modes = vane_dirs

        # --- hvac_modes: upgrade-only merge ---
        if self._pykumo.has_dry_mode() and HVACMode.DRY not in self._hvac_modes:
            self._hvac_modes.append(HVACMode.DRY)
        if self._pykumo.has_heat_mode() and HVACMode.HEAT not in self._hvac_modes:
            self._hvac_modes.append(HVACMode.HEAT)
        if self._pykumo.has_vent_mode() and HVACMode.FAN_ONLY not in self._hvac_modes:
            self._hvac_modes.append(HVACMode.FAN_ONLY)
        if self._pykumo.has_auto_mode() and HVACMode.HEAT_COOL not in self._hvac_modes:
            self._hvac_modes.append(HVACMode.HEAT_COOL)
            self._supported_features |= ClimateEntityFeature.TARGET_TEMPERATURE_RANGE

        # --- swing support flag: upgrade-only ---
        if self._pykumo.has_vane_direction():
            self._supported_features |= ClimateEntityFeature.SWING_MODE

        _LOGGER.debug(
            "Kumo %s capabilities: hvac_modes=%s fan_modes=%s swing_modes=%s",
            self._name,
            self._hvac_modes,
            self._fan_modes,
            self._swing_modes,
        )

    @property
    def unique_id(self):
        """Return unique id"""
        # For backwards compatibility, this ID is considered the primary
        return self._identifier

    async def async_added_to_hass(self) -> None:
        """Populate cached state if the coordinator has already refreshed."""
        await super().async_added_to_hass()
        if self.coordinator.last_update_success:
            self._refresh_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Refresh cached state when the coordinator updates."""
        self._refresh_state()
        super()._handle_coordinator_update()

    def _refresh_state(self) -> None:
        """Refresh cached properties and capabilities from pykumo."""
        for prop in KumoThermostat._update_properties:
            self._update_property(prop)
            if not self.available:
                # Get out early if it's failing
                break
        # Re-derive capability lists now that the profile may have been updated.
        self._refresh_capabilities()

    def _update_property(self, prop):
        """Call to refresh the value of a property -- may block on I/O."""
        try:
            do_update = getattr(self, f"_update_{prop}")
        except AttributeError:
            _LOGGER.debug(
                "Kumo %s: %s property updater not implemented", self._name, prop
            )
            return
        do_update()

    @property
    def supported_features(self):
        """Return the list of supported features."""
        return self._supported_features

    @property
    def _use_fahrenheit(self):
        """Return True if the user's HA config is set to Fahrenheit."""
        return self.hass.config.units.temperature_unit == UnitOfTemperature.FAHRENHEIT

    @property
    def native_temperature_unit(self):
        """Return the unit of measurement which this thermostat uses."""
        if self._use_fahrenheit:
            return UnitOfTemperature.FAHRENHEIT
        return UnitOfTemperature.CELSIUS

    @property
    def target_temperature_step(self):
        """Return the temperature step size."""
        if self._use_fahrenheit:
            return 1.0
        return 0.5

    @property
    def current_humidity(self):
        """Return the current humidity, if known."""
        return self._current_humidity

    def _update_current_humidity(self):
        """Refresh cached current humidity."""
        self._current_humidity = self._pykumo.get_current_humidity()

    @property
    def hvac_mode(self):
        """Return current hvac operation state."""
        return self._hvac_mode

    def _update_hvac_mode(self):
        """Refresh cached hvac mode."""
        mode = self._pykumo.get_mode()
        try:
            result = KUMO_STATE_TO_HA[mode]
        except KeyError:
            result = None
        self._hvac_mode = result
        if result is not None:
            self._store_last_hvac_mode(result, caller="_update_hvac_mode")

    def _get_cached_last_hvac_mode(self):
        """Return the cached last active hvac mode, if any."""
        if not self.hass or self._identifier is None:
            return None
        return get_last_hvac_mode(self.hass, self._identifier, self._hvac_modes)

    def _store_last_hvac_mode(self, hvac_mode, caller):
        """Persist last active hvac mode for turn_on."""
        if (
            hvac_mode in (None, HVACMode.OFF)
            or not self.hass
            or self._identifier is None
        ):
            return
        set_last_hvac_mode_value(self.hass, self._identifier, hvac_mode.value)
        _LOGGER.debug(
            "Kumo %s saved last hvac mode %s (via `%s`)",
            self._name,
            hvac_mode,
            caller,
        )

    @property
    def hvac_action(self) -> HVACAction | None:
        """Infer active heating/cooling vs idle state with plateau maintenance buffer.

        Compares raw Celsius values from pykumo (roomTemp vs spHeat/spCool) so
        Fahrenheit rounding and Mitsubishi's setpoint lookup table cannot skew
        the comparison (for example, when external temperatures are injected in
        0.1 C steps).
        """
        mode = self.hvac_mode
        if mode == HVACMode.OFF:
            return HVACAction.OFF

        try:
            if self._pykumo.get_standby():
                return HVACAction.IDLE
        except Exception:  # noqa: BLE001
            pass

        if mode == HVACMode.FAN_ONLY:
            return HVACAction.FAN

        if mode == HVACMode.DRY:
            return HVACAction.DRYING

        curr = self._pykumo.get_current_temperature()
        if curr is None:
            # Cannot infer without temperature reading
            if mode == HVACMode.HEAT:
                return HVACAction.HEATING
            if mode == HVACMode.COOL:
                return HVACAction.COOLING
            return HVACAction.IDLE

        buf = MAINTENANCE_BUFFER_C

        # 1. Pure Heating
        if mode == HVACMode.HEAT:
            target = self._pykumo.get_heat_setpoint()
            if target is not None:
                # Inside buffer: still maintaining plateau -> HEATING
                # Cleared buffer: satisfied -> IDLE
                return HVACAction.HEATING if curr < target + buf else HVACAction.IDLE
            return HVACAction.HEATING

        # 2. Pure Cooling
        if mode == HVACMode.COOL:
            target = self._pykumo.get_cool_setpoint()
            if target is not None:
                # Inside buffer: still maintaining plateau -> COOLING
                # Cleared buffer: satisfied -> IDLE
                return HVACAction.COOLING if curr > target - buf else HVACAction.IDLE
            return HVACAction.COOLING

        # 3. Dual Setpoint (Auto / Heat-Cool)
        if mode == HVACMode.HEAT_COOL:
            target_low = self._pykumo.get_heat_setpoint()
            target_high = self._pykumo.get_cool_setpoint()

            if target_low is not None and curr < target_low + buf:
                return HVACAction.HEATING
            if target_high is not None and curr > target_high - buf:
                return HVACAction.COOLING
            return HVACAction.IDLE

        return HVACAction.IDLE

    @property
    def hvac_modes(self):
        """Return the list of available operation modes."""
        return self._hvac_modes

    @property
    def fan_mode(self):
        """Return current fan setting."""
        return self._fan_mode

    def _update_fan_mode(self):
        """Refresh cached fan mode."""
        self._fan_mode = self._pykumo.get_fan_speed()

    @property
    def fan_modes(self):
        """Return the list of available operation modes."""
        return self._fan_modes

    @property
    def swing_mode(self):
        """Return current swing setting."""
        return self._swing_mode

    def _update_swing_mode(self):
        """Refresh cached swing mode."""
        self._swing_mode = self._pykumo.get_vane_direction()

    @property
    def swing_modes(self):
        """Return the list of available operation modes."""
        return self._swing_modes

    @property
    def native_current_temperature(self):
        """Return the current temperature."""
        return self._current_temperature

    def _update_current_temperature(self):
        """Refresh cached current temperature."""
        temp = self._pykumo.get_current_temperature()
        if self._use_fahrenheit:
            temp = c_to_f(temp)
        self._current_temperature = temp

    @property
    def native_target_temperature(self):
        """Return the temperature we try to reach."""
        return self._target_temperature

    def _update_target_temperature(self):
        """Refresh the cached target temperature."""
        temp = None
        idumode = self.hvac_mode
        if idumode == HVACMode.HEAT:
            temp = self._pykumo.get_heat_setpoint()
        elif idumode == HVACMode.COOL:
            temp = self._pykumo.get_cool_setpoint()
        else:
            temp = None
        if self._use_fahrenheit:
            temp = c_to_f(temp)
        self._target_temperature = temp

    @property
    def native_target_temperature_high(self):
        """Return the high dual setpoint temperature."""
        return self._target_temperature_high

    def _update_target_temperature_high(self):
        """Refresh the cached target cooling setpoint."""
        temp = None
        idumode = self.hvac_mode
        if idumode == HVACMode.HEAT_COOL:
            temp = self._pykumo.get_cool_setpoint()
        else:
            temp = None
        if self._use_fahrenheit:
            temp = c_to_f(temp)
        self._target_temperature_high = temp

    @property
    def native_target_temperature_low(self):
        """Return the low dual setpoint temperature."""
        return self._target_temperature_low

    def _update_target_temperature_low(self):
        """Refresh the cached target heating setpoint."""
        temp = None
        idumode = self.hvac_mode
        if idumode == HVACMode.HEAT_COOL:
            temp = self._pykumo.get_heat_setpoint()
        else:
            temp = None
        if self._use_fahrenheit:
            temp = c_to_f(temp)
        self._target_temperature_low = temp

    @property
    def battery_percent(self):
        """Return the battery percentage of the attached sensor (if any)."""
        return self._battery_percent

    def _update_battery_percent(self):
        """Refresh the cached battery percentage."""
        percent = self._pykumo.get_sensor_battery()
        self._battery_percent = percent

    @property
    def filter_dirty(self):
        """Return whether filter is dirty."""
        return self._filter_dirty

    def _update_filter_dirty(self):
        """Refresh the cached filter_dirty attribute."""
        dirty = self._pykumo.get_filter_dirty()
        self._filter_dirty = dirty

    @property
    def rssi(self):
        """Return WiFi RSSI, if any."""
        return self._rssi

    def _update_rssi(self):
        """Refresh the cached rssi attribute."""
        rssi = self._pykumo.get_wifi_rssi()
        self._rssi = rssi

    @property
    def sensor_rssi(self):
        """Return sensor RSSI, if any."""
        return self._sensor_rssi

    def _update_sensor_rssi(self):
        """Refresh the cached sensor_rssi attribute."""
        rssi = self._pykumo.get_sensor_rssi()
        self._sensor_rssi = rssi

    @property
    def runstate(self):
        """Return unit's current runstate."""
        return self._runstate

    def _update_runstate(self):
        """Refresh the cached runstate attribute."""
        runstate = self._pykumo.get_runstate()
        self._runstate = runstate

    @property
    def defrost(self):
        """Return whether in defrost mode."""
        return self._defrost

    def _update_defrost(self):
        """Refresh the cached defrost attribute."""
        defrost = self._pykumo.get_defrost()
        self._defrost = defrost

    @property
    def extra_state_attributes(self):
        """Return the state attributes of the device."""
        attr = {}
        if self._battery_percent is not None:
            attr[ATTR_BATTERY_LEVEL] = self._battery_percent
        if self._filter_dirty is not None:
            attr[ATTR_FILTER_DIRTY] = self._filter_dirty
        if self._defrost is not None:
            attr[ATTR_DEFROST] = self._defrost
        if self._rssi is not None:
            attr[ATTR_RSSI] = self._rssi
        if self._sensor_rssi is not None:
            attr[ATTR_SENSOR_RSSI] = self._sensor_rssi
        if self._runstate is not None:
            attr[ATTR_RUNSTATE] = self._runstate
        temp_source = self._pykumo.get_temp_source()
        if temp_source is not None:
            attr[ATTR_TEMP_SOURCE] = temp_source
        active_thermistor = self._pykumo.get_active_thermistor()
        if active_thermistor is not None:
            attr[ATTR_ACTIVE_THERMISTOR] = active_thermistor

        return attr

    async def async_set_temp_source(self, source):
        """Set which temperature the unit regulates on.

        "api" means the temperature sent with set_room_temperature.
        """
        if not self.available:
            _LOGGER.warning("Kumo %s is not available", self._name)
            return
        response = await self.hass.async_add_executor_job(
            self._pykumo.set_temp_source, source
        )
        _LOGGER.debug(
            "Kumo %s set temp source %s response: %s", self._name, source, response
        )
        self._schedule_refresh()

    async def async_set_room_temperature(self, temperature):
        """Send the unit a room temperature from another sensor.

        The temperature is in the entity's native unit; the unit itself takes Celsius.
        Only used while the temp source is "api". The unit treats the value as stale
        if it isn't re-sent every few minutes, and then falls back to its own sensor.
        """
        if not self.available:
            _LOGGER.warning("Kumo %s is not available", self._name)
            return
        if self.native_temperature_unit == UnitOfTemperature.FAHRENHEIT:
            # Plain arithmetic, not the setpoint lookup table: this is a measured
            # temperature, not one of the unit's setpoint steps.
            celsius = (temperature - 32) * 5 / 9
        else:
            celsius = temperature
        if not ROOM_TEMP_MIN_C <= celsius <= ROOM_TEMP_MAX_C:
            raise ServiceValidationError(
                f"Room temperature {temperature} {self.native_temperature_unit} is "
                f"outside {ROOM_TEMP_MIN_C}-{ROOM_TEMP_MAX_C} °C"
            )
        response = await self.hass.async_add_executor_job(
            self._pykumo.set_injected_room_temp, round(celsius, 1)
        )
        _LOGGER.debug(
            "Kumo %s injected room temperature %s (%.1f C) response: %s",
            self._name,
            temperature,
            celsius,
            response,
        )
        self._schedule_refresh()

    async def _delayed_refresh(self) -> None:
        """Wait briefly for the unit to apply a command, then refresh coordinator state."""
        try:
            delay = self.coordinator.post_command_refresh_delay
            await asyncio.sleep(delay)
            await self.coordinator.async_request_refresh()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _LOGGER.debug(
                "Kumo %s post-command refresh failed", self._name, exc_info=True
            )

    def _schedule_refresh(self) -> None:
        """Schedule a debounced post-command refresh, canceling any pending one."""
        if self._pending_refresh_task is not None:
            self._pending_refresh_task.cancel()
        self._pending_refresh_task = self.hass.async_create_task(
            self._delayed_refresh()
        )

    async def async_will_remove_from_hass(self) -> None:
        """Cancel any pending refresh task when entity is removed."""
        if self._pending_refresh_task is not None:
            self._pending_refresh_task.cancel()
            self._pending_refresh_task = None
        await super().async_will_remove_from_hass()

    async def async_set_temperature(self, **kwargs):
        """Set new target temperature."""
        _LOGGER.debug(
            "Kumo %s set temp: %s, current mode %s",
            self._name,
            pprint.pformat(kwargs),
            self._hvac_mode,
        )

        if not self.available:
            _LOGGER.warning("Kumo %s is not available", self._name)
            return

        # Validate arguments
        current_mode = self._hvac_mode
        proposed_mode = kwargs.get(ATTR_HVAC_MODE)
        target_mode = proposed_mode or current_mode

        if target_mode not in [HVACMode.HEAT_COOL, HVACMode.COOL, HVACMode.HEAT]:
            _LOGGER.warning(
                "Kumo %s not setting target temperature for mode %s",
                self._name,
                target_mode,
            )
            return

        target = {}
        try:
            if target_mode == HVACMode.HEAT_COOL:
                target["cool"] = kwargs.get(ATTR_TARGET_TEMP_HIGH)
                target["heat"] = kwargs.get(ATTR_TARGET_TEMP_LOW)
                if target["cool"] < target["heat"]:
                    _LOGGER.warning(
                        "Kumo %s heat_cool setpoints are inverted", self._name
                    )
                    target["cool"] = target["heat"]
            elif target_mode == HVACMode.COOL:
                target["cool"] = kwargs.get(ATTR_TEMPERATURE)
            elif target_mode == HVACMode.HEAT:
                target["heat"] = kwargs.get(ATTR_TEMPERATURE)
        except KeyError as ke:
            _LOGGER.warning(
                "Kumo %s set temp: %s required to set temp for %s ",
                self._name,
                ke,
                target_mode,
            )
            return

        if current_mode != target_mode:
            await self.async_set_hvac_mode(target_mode, refresh=False)

        if self._use_fahrenheit:
            if "cool" in target and target["cool"] is not None:
                target["cool"] = f_to_c(target["cool"])
            if "heat" in target and target["heat"] is not None:
                target["heat"] = f_to_c(target["heat"])

        if target.get("cool") is not None and target.get("heat") is not None:
            # Set the heat_cool pair with a single adapter command so the
            # unit can never be left holding one new setpoint and one stale
            # one if a command is lost (see pykumo.set_auto_setpoints).
            response = await self.hass.async_add_executor_job(
                self._pykumo.set_auto_setpoints, target["cool"], target["heat"]
            )
            _LOGGER.debug(
                "Kumo %s set heat_cool temps response: %s",
                self._name,
                str(response),
            )
        else:
            if "cool" in target:
                response = await self.hass.async_add_executor_job(
                    self._pykumo.set_cool_setpoint, target["cool"]
                )
                _LOGGER.debug(
                    "Kumo %s set %s temp response: %s",
                    self._name,
                    "cool",
                    str(response),
                )
            if "heat" in target:
                response = await self.hass.async_add_executor_job(
                    self._pykumo.set_heat_setpoint, target["heat"]
                )
                _LOGGER.debug(
                    "Kumo %s set %s temp response: %s",
                    self._name,
                    "heat",
                    str(response),
                )

        self._schedule_refresh()

    async def async_set_hvac_mode(
        self, hvac_mode, caller="async_set_hvac_mode", refresh=True
    ):
        """Set new target operation mode."""
        try:
            mode = HA_STATE_TO_KUMO[hvac_mode]
        except KeyError:
            mode = "off"

        if not self.available:
            _LOGGER.warning("Kumo %s is not available", self._name)
            return

        response = await self.hass.async_add_executor_job(self._pykumo.set_mode, mode)
        _LOGGER.debug(
            "Kumo %s set mode %s (via `%s`) response: %s",
            self._name,
            hvac_mode,
            caller,
            response,
        )
        self._store_last_hvac_mode(hvac_mode, caller=caller)
        if refresh:
            self._schedule_refresh()

    async def async_set_swing_mode(self, swing_mode):
        """Set new vane swing mode."""
        if not self.available:
            _LOGGER.warning("Kumo %s is not available", self._name)
            return

        response = await self.hass.async_add_executor_job(
            self._pykumo.set_vane_direction, swing_mode
        )
        _LOGGER.debug("Kumo %s set swing mode response: %s", self._name, response)
        self._schedule_refresh()

    async def async_set_fan_mode(self, fan_mode):
        """Set new fan speed mode."""
        if not self.available:
            _LOGGER.warning("Kumo %s is not available", self._name)
            return

        response = await self.hass.async_add_executor_job(
            self._pykumo.set_fan_speed, fan_mode
        )
        _LOGGER.debug("Kumo %s set fan speed response: %s", self._name, response)
        self._schedule_refresh()

    async def async_turn_off(self):
        """Turn the climate off. This implements https://www.home-assistant.io/integrations/climate/#action-climateturn_off."""
        await self.async_set_hvac_mode(HVACMode.OFF, caller="async_turn_off")

    async def async_turn_on(self):
        """Turn the climate on. This implements https://www.home-assistant.io/integrations/climate/#action-climateturn_on."""
        target_mode = self._get_cached_last_hvac_mode()
        if target_mode is None:
            for mode in self._hvac_modes:
                if mode != HVACMode.OFF:
                    target_mode = mode
                    break
        if target_mode is None:
            _LOGGER.warning("Kumo %s has no valid hvac mode to turn on", self._name)
            return
        await self.async_set_hvac_mode(target_mode, caller="async_turn_on")
