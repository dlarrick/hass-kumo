"""Constants for the Kumo integration."""

from datetime import timedelta
from typing import Final

from homeassistant.const import Platform

DEFAULT_NAME = "Kumo"
DOMAIN = "kumo"
KUMO_DATA = "data"
KUMO_DATA_COORDINATORS = "coordinators"
KUMO_CONFIG_CACHE = "kumo_cache.json"
KUMO_CONFIG_CACHE_BACKUP = "kumo_cache.json.bak"
CONF_CONNECT_TIMEOUT = "connect_timeout"
CONF_RESPONSE_TIMEOUT = "response_timeout"
CONF_SCAN_INTERVAL = "scan_interval"
DEFAULT_SCAN_INTERVAL = 60  # seconds
CONF_POST_COMMAND_REFRESH_DELAY = "post_command_refresh_delay"
DEFAULT_POST_COMMAND_REFRESH_DELAY = 2.0  # seconds
CONF_REGION = "region"
CONF_CANADA_APP_VERSION = "canada_app_version"
CONF_DEVICE_TOKEN = "device_token"
MAX_AVAILABILITY_TRIES = 3  # How many times we will attempt to update from a kumo before marking it unavailable

DHCP_DISCOVERED_KEY = f"{DOMAIN}_dhcp_discovered"

PLATFORMS: Final = [Platform.CLIMATE, Platform.SENSOR]

SCAN_INTERVAL = timedelta(seconds=DEFAULT_SCAN_INTERVAL)
