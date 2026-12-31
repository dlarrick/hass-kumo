# Mitsubishi Kumo Cloud

[![GitHub Release](https://img.shields.io/github/v/release/dlarrick/hass-kumo)](https://github.com/dlarrick/hass-kumo/releases)
[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://github.com/hacs/integration)


--------------------------------------

## Home Assistant component
Mitubishi Kumo Cloud (Kumo for short) is a custom component for Home Assistant that allows you to control Mitsubishi mini-split units that are connected to the Mitsubishi KumoCloud service.

- For US (North American) market mini-splits with a KumoCloud WiFi interface (for example, PAC-USWHS002-WF-2).
- Implements standard Home Assistant [`climate`](https://www.home-assistant.io/integrations/climate/) entities.
- Supports reading and setting the mode (heat/cool/etc.), setpoint, fan speed, and vane swing.
- Supports fully local control, except for initial setup. (See Local cache & safety backup in Configuration for details.)
- Supports displaying the Outdoor Temperature for Kumo Station.
- Supports displaying Wi-Fi signal strength (RSSI) of each unit (disabled by default).

## Current Status
Mitsubishi has once again made changes that prevent us from retrieving local-control credentials from the cloud service (Comfort) in the US (see [#78](https://github.com/dlarrick/pykumo/issues/78) and [#233](https://github.com/dlarrick/hass-kumo/issues/233) / [#230](https://github.com/dlarrick/hass-kumo/issues/230)).

As of `hass-kumo` **v1.1.0** (`pykumo` **1.1.0**), community-maintained support for **Canadian** accounts is included, using Mitsubishi Electric Sales Canada's `/login/v2` endpoint (`mesca-prod.kumocloud.com`). Try the default `2.2.0` mode first (no `deviceToken` required); `2.28.5` with an optional mobile `deviceToken` is also available. See [Canadian Accounts](#canadian-accounts-community-supported--best-effort) below.

What does this mean for you?
* **Existing US users:** If it's working for you, **don't change anything** (especially not network-related) and **safeguard your `.storage/kumo.cache` / `kumo_cache.json` file**.
* **New US users (or newly added units):** You are out of luck for retrieving new local credentials from the US Comfort cloud. I recommend the [esp32 route](https://github.com/dlarrick/hass-kumo/issues/190) if you have the technical skills.
* **Canadian users:** Initial local-credential retrieval works by selecting **Region: Canada** (try the default `2.2.0` mode without a `deviceToken` first; `2.28.5` with an optional captured `deviceToken` is also supported). **Back up `.storage/kumo.cache` immediately** once setup succeeds!
* If you are a new user and are OK with a cloud-based integration, consider [ha_kumo_ws](https://github.com/EnumC/ha_kumo_ws).

## Installation

**Requirements**: Home Assistant **2026.11.0** or newer is required.

**Note**: Kumo is not included in Home Assistant as an official integration. Instead, the recommended way to install it is through the [Home Assistant Community Store](https://hacs.xyz/) (HACS).

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=dlarrick&repository=hass-kumo&category=integration)

You can install Kumo in one of two ways.

- **Automatic Installation (Recommended).** Click the "Open in Home Assistant" badge above, or open HACS in your Home Assistant instance, search for "Kumo", select **Mitsubishi Kumo Cloud**, click **Download**, and restart Home Assistant.
- **Manual Installation.** To control your installation yourself, download the hass-kumo repo, and copy the `custom_components/kumo` directory into `<config_dir>/custom_components/kumo` within your Home Assistant configuration directory. Then restart Home Assistant.

We recommend using the HACS installation method, which makes future updates to Kumo easy to track and install.

## Configuration

Configure Kumo using the Home Assistant user interface.

1. In Home Assistant, go to Settings ➤ Devices & Services ➤ Integrations, and click **➕ Add Integration**.
2. Search for "Kumo" and select the **Kumo** item.
3. Confirm your **Region** (automatically defaulted from your Home Assistant country under *Settings ➤ System ➤ General* for Canada and the US/territories; other countries must pick explicitly), and enter your KumoCloud username (email address) and password.
   - **Canadian accounts only:** When **Canada** is selected, a **Canada Login App Version** dropdown appears (default **`2.2.0`**, which requires **no** `deviceToken`). If you switch to **`2.28.5`**, an optional **Device Token (Canada)** field also appears (see [Canadian Accounts](#canadian-accounts-community-supported--best-effort) below).
4. Click **Submit** to enable the integration and begin device discovery.
5. Once discovery is complete:
   - You'll be prompted to assign a room (Area in Home Assistant terminology) for all discovered devices.
   - You _might_ be prompted to assign IP addresses for devices where Kumo didn’t receive an IP address from the KumoCloud service. See details below.

### Canadian Accounts (Community-Supported / Best-Effort)

> [!WARNING]
> **Important disclaimer:** The maintainer of `hass-kumo` and `pykumo` lives in the United States, does **not** have a Canadian Mitsubishi account or access to `mesca-prod.kumocloud.com`, and has **no way to test, diagnose, or fix** Canadian cloud login issues. Canadian support is strictly community-maintained on a best-effort basis (see [#232](https://github.com/dlarrick/hass-kumo/issues/232) and [pykumo#62](https://github.com/dlarrick/pykumo/issues/62)). **If Mitsubishi Canada changes its API or this breaks for you, you get to keep both broken pieces — pull requests are welcome!**

#### Canadian login modes (Beta Testing)
Canadian Mitsubishi accounts authenticate against `https://mesca-prod.kumocloud.com/login/v2` (the Kumo Cloud v2 backend still used in Canada) rather than the US Comfort V3 backend, and `/login/v2` returns each unit's local-control `password` and `cryptoSerial` directly in the login response.

Community reports show that `appVersion` `2.2.0` works **without** a `deviceToken` for at least some Canadian accounts, while `2.28.5` was previously captured with a mobile `deviceToken`. During beta testing, the Canada setup form exposes three combinations—please try them and report which ones succeed or fail (along with any logged HTTP status code) on [#232](https://github.com/dlarrick/hass-kumo/issues/232):
1. **`2.2.0`** *(default — try first)*: Legacy JSON format, omits `deviceToken` completely. No proxy capture needed.
2. **`2.28.5` with Device Token left blank**: Mobile app format, omits `deviceToken` completely.
3. **`2.28.5` with Device Token supplied**: Mobile app format with a captured `deviceToken` (see below).

#### Step 1: Run initial setup in Home Assistant
1. Add the **Kumo** integration and ensure **Region** is set to **Canada** (pre-selected automatically if your Home Assistant country is Canada).
2. Enter your account email and password with **Canada Login App Version** set to **`2.2.0`** (default) and click **Submit**.
3. If your indoor unit's local IP address is not automatically discovered via DHCP, enter the unit's local IP address when prompted (and configure a DHCP reservation on your router).

#### Optional fallback: Capturing a `deviceToken` (only if tokenless login fails)
1. Install the **Mitsubishi Comfort** mobile app on your phone and log in to your Canadian account.
2. Capture the app's HTTPS login traffic using a local intercepting proxy (such as [mitmproxy](https://mitmproxy.org/)).
3. Find the `POST https://mesca-prod.kumocloud.com/login/v2` request body and copy the `deviceToken` value.
   - Select **`2.28.5`** in Home Assistant and paste either the raw token string or the `deviceToken:<value>` snippet; `pykumo` normalizes it automatically.

> [!CAUTION]
> **Never post raw HAR files, proxy captures, or `deviceToken` values in GitHub issues, discussions, or pull requests.** They contain your account password, `deviceToken`, session tokens, local adapter `password`s, `cryptoSerial` values, and local MAC/IP addresses. Always redact those fields before sharing logs. (Home Assistant's built-in **Download Diagnostics** redacts `device_token`, `deviceToken`, `device`, `password`, and `cryptoSerial` automatically.)

#### Step 2: Back up `.storage/kumo.cache` immediately
- **Steady state is 100% local:** Once initial setup writes your units' `password` and `cryptoSerial` to `.storage/kumo.cache`, Home Assistant talks directly to your Wi-Fi adapters over your LAN on every restart and poll—**the Canadian cloud server and `deviceToken` are not contacted or required again** unless you lose your cache, add new indoor units, or run **Reconfigure**.
- **Guard your cache:** Mitsubishi Canada could migrate `mesca-prod.kumocloud.com` to the Comfort V3 backend at any time, just like Mitsubishi US did. Keep a backup of `.storage/kumo.cache` (it is included in standard Home Assistant backups). If you ever need to restore credentials manually, use **Configure ➤ Unit Settings** to enter each unit's `ip_address`, `password` (base64), and `cryptoSerial` (hex).
- **Known caveats:** Canadian login has been field-tested primarily on single-unit setups; multi-zone and Kumo Station accounts are supported via recursive `zoneTable` extraction but are community-tested.

Once the Kumo integration is added, you'll have a card for it on the Integrations page. (Integrations are sorted by name, and the name of this integration is "Kumo".) The Kumo integration card includes a **Configure** link and a **Reconfigure** menu option:

- **Local cache & safety backup:** Kumo always prefers the locally cached unit credentials on startup (the older `prefer_cache` option has been removed; KumoCloud is only queried on startup if the cache is empty, or on demand via **Reconfigure**). The cache is stored in Home Assistant's `.storage/kumo.cache` file. On upgrade from older versions, your existing `config/kumo_cache.json` is left untouched, a one-time safety copy is saved to `config/kumo_cache.json.bak`, and neither legacy file is ever overwritten again. **Back up these files** — Mitsubishi's cloud APIs no longer reliably return the unit `password` and `cryptoSerial` keys needed for local control.
- **Restoring unit credentials / IP addresses:** Under **Configure ➤ Unit Settings**, you can update a unit's local `ip_address` or manually re-supply its `password` (base64) and `cryptoSerial` (hex) from a backup if they are ever missing.
- **Reauthenticate / Reconfigure:** Use **Reconfigure** (or the reauthentication prompt) on the Kumo integration card to update your KumoCloud username/password or refresh unit info from KumoCloud on demand without removing the integration.
- `connect_timeout` and `response_timeout`, if set, control network timeouts for each command or status poll from the indoor unit(s). Increase these numbers if you see frequent log messages about timeouts. Decrease these numbers to improve overall Home Assistant responsiveness if you anticipate your units being offline.

### DHCP Discovery

Kumo supports automatic discovery of your indoor units via DHCP. When a Kumo adapter requests an IP address, Home Assistant can automatically detect it if the [DHCP integration](https://www.home-assistant.io/integrations/dhcp/) is active.

The integration specifically monitors for devices with MAC addresses starting with the following prefixes:
* `24:CD:8D` (Mitsumi Electric)
* `38:8D:3D` (Mitsubishi Electric)
* `50:26:EF` (Murata)
* `70:74:14` (Ampak Technology)
* `70:87:A7` (Mitsubishi Electric)

During initial setup or reconfiguration, Kumo will use these discovered IP addresses to match with the credentials retrieved from your KumoCloud account. This significantly simplifies setup as it often removes the need to manually enter IP addresses.

### IP Addresses

Kumo accesses your indoor units directly on the local LAN using their IP address, discovered at setup time from the Kumo Cloud web service or via DHCP discovery. It is **strongly** recommended that you set a fixed IP address for your indoor unit(s), using something like a DHCP reservation.

If DHCP discovery is unable to find a unit, and the Kumo Cloud web service does not provide an address, you will be prompted to supply the address(es) as part of setup or reconfiguration. To obtain these addresses, you will need to find the MAC address of each indoor unit; it should be on a sticker on the outside of the WiFi interface.

Given each MAC address, go into your WiFi router's admin interface and write down the IP address assigned to each one. It should be in dotted-quad notation e.g. `192.168.1.141`. **Note:** Depending on your router, this is likely to be where you can permanently reserve an IP address, which is **highly recommended**

For example, for an EERO system, go to `Network Settings / Advanced settings / Reservations and Port Forwarding / Add a reservation`. Then select the device and click save. If you changed the IP address, just restart that indoor unit and it’ll come back with the IP you reserved for it.

Back in Home Assistant, it will show you the MAC address and ask you for the corresponding IP address. Use what you wrote down to fill in this info.

It's also possible to edit the IP address of existing units through the UI using the **Configure** link on Kumo's tile in the Integrations section of Settings.

If you continue to have connection issues with your units, try using the Kumo Cloud app to force a refresh of your devices with KumoCloud. Quoting @rhasselbaum's [Gist](https://gist.github.com/rhasselbaum/2e528ca6efc0c8adc765c0117d2c9389):
> So back into **Installer Settings**. I clicked on the unit there, and under **Advanced**, there is a **Refresh Settings** option. Bingo! This resynchronizes the state of the device with Kumo Cloud, apparently. Clicked that, restarted HA again, and finally, it shows up!

## Troubleshooting
### Unable to set up / indoor units not found
This integration retrieves critical information (such as IP address and local security keys) from the Kumo Cloud service run by Mitsubishi. This service seems to take a while (even up to several days) to update after network changes or on a fresh install. If you're impatient or the integration is still not setting up after several days, try the suggestions under the "IP Addresses" section above.

### WiFi
The most common cause of flaky behavior is weak WiFi signal at the indoor unit. Try measuring WiFi strength (2.4 GHz only) with a phone app. Also try repositioning the Mitsubishi WiFi adapter within the unit, positioning it close to the plastic exterior rather than metal interior components.

### API errors
In early 2023 Mitsubishi appears to have made some change that makes the WiFi adapter less reliable. My educated guess is that it has a memory leak. See [Issue 105](https://github.com/dlarrick/hass-kumo/issues/105) in the hass-kumo repository for discussion.

As a result of this issue, if you are seeing `serializer_error` or (especially) `__no_memory` errors consistently in your HA logs, it's likely that your indoor unit needs power-cycling. Unfortunately the easiest way is probably at the circuit breaker for the entire mini-split system.

## Home Assistant Entities and Control

Each indoor unit appears as a separate [`climate`](https://www.home-assistant.io/integrations/climate/) entity in Home Assistant. Entity names are derived from the name you created for the unit in KumoCloud. For example, `climate.bedroom` or `climate.living_room`.

Entity attributes can tell you more about the current state of the indoor unit, as well as the unit's capabilities. Attributes can include the following:

- `hvac_modes`: The different modes of operation supported by the unit. For example: `off, cool, dry, heat, fan_only`.
- `min_temp`: The minimum temperature the unit can be set to. For example, `45`.
- `max_temp`: The maximum temperature the unit can be set to: For example, `95`.
- `fan_modes`: The different modes supported for the fan. This corresponds to fan speed, and noise. For example: `superQuiet, quiet, low, powerful, superPowerful, auto`.
- `swing_modes`: The different modes supported for the fan vanes. For example: `horizontal, midhorizontal, midpoint, midvertical, vertical, auto, swing`.
- `current_temperature`: The current ambient temperature, as sensed by the indoor unit. For example, `73`.
- `temperature`: The target temperature. For example, `77`.
- `fan_mode`: The current mode for the fan. For example, `auto`.
- `hvac_action`: The current operating action for the unit (for example, `heating`, `cooling`, or `idle`). Note that the Kumo Wi-Fi adapter API does not expose compressor or actual equipment run state: `hvac_action` reports `idle` if the unit sets its `standby` flag, and otherwise estimates calling vs. idle by comparing the unit's `roomTemp` against the active setpoint (in °C, with a 0.3 °C plateau buffer). Because Mitsubishi inverter units use internal hysteresis and variable-speed modulation, `hvac_action` near the setpoint is an estimate rather than a direct indicator of whether the indoor/outdoor equipment is running.
- `swing_mode`: The current mode for the fan vanes. For example, `auto`.
- `filter_dirty`: Indicates whether the indoor unit's filter is dirty. For example, `false`. (Not sure how dirty the filter needs to be for this to read `true`, but we've never seen it ourselves.)
- `defrost`: Whether the unit is in defrost mode. For example, `false`.
- `friendly_name`: The KumoCloud name for the indoor unit, usually the room. For example, `Bedroom`.

## Home Assistant Services and Control

Use the standard `climate` service calls to control or automate each unit. Available services can include:

- `climate.set_temperature`
- `climate.set_fan_mode`
- `climate.set_hvac_mode`
- `climate.set_swing_mode`
- `climate.turn_on`
- `climate.turn_off`

Specific support and behavior can vary, depending on the capabilities of your indoor unit.
When `climate.turn_on` is called, the integration restores the last active HVAC mode for that unit using the `Last HVAC Mode` sensor.

### Using a different temperature sensor

Wall units mounted high up often read well above the temperature where people are. The integration can send the
unit a room temperature from any other Home Assistant sensor, and the unit then regulates on that reading instead
of its own:

- `kumo.set_temp_source` with `source: api` switches the unit to the injected temperature.
- `kumo.set_room_temperature` with `temperature: <value>` sends it, in Home Assistant's temperature unit
  (Fahrenheit is converted to Celsius for the unit). Re-send it every few minutes: the unit ignores
  a stale value and falls back to its own sensor, so it fails safe if Home Assistant stops.

The `temp_source` and `active_thermistor` attributes show what the unit is using (`active_thermistor` is `api`
while an injected temperature is live). Example automation:

```yaml
automation:
  - alias: Living room mini split uses the room sensor
    triggers:
      - trigger: time_pattern
        minutes: /2
    conditions:
      - condition: template
        value_template: "{{ states('sensor.living_room_temperature') | is_number }}"
    actions:
      - if: "{{ state_attr('climate.living_room', 'temp_source') != 'api' }}"
        then:
          - action: kumo.set_temp_source
            target: {entity_id: climate.living_room}
            data: {source: api}
      - action: kumo.set_room_temperature
        target: {entity_id: climate.living_room}
        data: {temperature: "{{ states('sensor.living_room_temperature') }}"}
```

Not every adapter firmware may support this; if `active_thermistor` never shows `api`, yours doesn't.

## Home Assistant Sensors

Useful information from indoor units is provided as attributes on the associated `climate` entity. This data can be turned into sensors in one of two ways: sensors provided by the integration, or template sensors from the main entity's attributes.

### Sensors
By default sensors for current temperature and last HVAC mode are enabled. It's possible to enable sensors for a few other values, if available:
- WiFi RSSI signal strength
- Current Humidity (provided by a linked PAC-USWHS003 or MHK2 device)
- PAC sensor battery level
- Sensor RSSI signal strength
- Outdoor temperature (provided by Kumo Station)

To enable these optional sensors, click on the Kumo tile in Settings -> Devices and Services, go into the Devices section, click on the indoor unit (or Kumo Station) and enable them under Sensors.

### Template Sensors

For additional attributes not covered above, or if you require more customization, you can convert attributes to sensors using [templates](https://community.home-assistant.io/t/using-attributes-in-lovelace/72672). For example, here's a simple sensor for the target temperature.

```yaml
# Get attribute of climate state in form of sensor
- platform: template
  sensors:
    thermostat_target_temperature_bedroom:
      friendly_name: "Target Temperature"
      unit_of_measurement: '°F'
      value_template: "{{ state_attr('climate.bedroom', 'temperature') }}"
```

Here's a more complex template that sets additional entity attributes and takes certain error conditions into consideration:

```yaml
- platform: template
  sensors:
    temperature_bedroom_current:
      friendly_name: "Bedroom Temperature"
      device_class: temperature
      unit_of_measurement: "°F"
      value_template: >-
        {%- if state_attr('climate.bedroom', 'current_temperature') != None %}
          {{state_attr('climate.bedroom','current_temperature') | float }}
        {%- endif %}
      availability_template: >-
        {%- if not is_state('climate.bedroom', 'unavailable') %}
          true
        {%- endif %}
```

This template was suggested in the community thread (see Support, below). It can be especially useful if, for example, you're experiencing connection issues with the integration due to problems with your wireless network.

## Support

For support, see the [Kumo integration thread](https://community.home-assistant.io/t/mitsubishi-kumo-cloud-integration/121508) on the Home Assistant community. (To skip early development discussions, start with [the official availability announcement](https://community.home-assistant.io/t/mitsubishi-kumo-cloud-integration/121508/128) in that thread.)

For bugs or feature improvements, feel free to create a GitHub issue or pull request.

## Implementation Notes

- Native Python version ("kumo" platform) utilizes the [pykumo](https://github.com/dlarrick/pykumo) Python library.
- Design and implementation done in compliance with Home Assistant coding guidelines.
- Based on the [InComfort](https://github.com/royduin/home-assistant-incomfort) unofficial Home Assistant module as an example.
- Many thanks to the [KumoJS](https://github.com/sushilks/kumojs) Node.js module author, who did the hard work of reverse-engineering how to access the Wi-Fi interface locally.

## TODO

- Debugging for different types of indoor units.
- Explore if other local APIs are available to provide additional useful information (whether a unit is calling, etc.).
- Code cleanup. Code reviews welcome!
- Possible enhancement: allow setup and control of schedules and operating modes on the indoor unit itself.
- Possibly work toward inclusion as an official Home Assistant integration.

## Status

- As of June 2019, the legacy module using KumoJS has been working fine for me for several months.
- As of July 20, 2019, the master branch contains a version compatible with the Climate 1.0 API (i.e. Home Assistant 0.96 and later). The `pre-0.96` branch contains the code compatible with older versions.
- In August 2019 I began work to implement and switch to a native Python module.
- As of December 2019 there are a handful of people (including myself) successfully using the native Python module in Home Assistant.
- As of January 2020, Kumo is available in the HACS default store, and I consider it feature-complete and stable.
- April 2020, updated this README documentation file.
- July 2022, updated this README file again for changed Home Assistant user interface elements, and other clarifications.

## Historical Comfort App Breakage

In June 2025, the rollout of Mitsubishi's new Comfort app (replacing Kumo Cloud) and its V3 server-side API broke the ability for new users (and anyone whose configuration changed) to retrieve unit passwords needed for local control.

**This has been fixed.** [pykumo 0.4.0](https://github.com/dlarrick/pykumo/releases/tag/v0.4.0) (February 2026) added V3 API support for credential retrieval with local network discovery ([pykumo#59](https://github.com/dlarrick/pykumo/pull/59), resolving [pykumo#58](https://github.com/dlarrick/pykumo/issues/58)). hass-kumo v0.4.1+ includes this fix. New installs, reinstalls, and reconfigurations all work again.

See [#189](https://github.com/dlarrick/hass-kumo/issues/189) for the full discussion.

## License

[MIT](LICENSE)
