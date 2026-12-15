"""Constants for BTAlliance Mesh Lights integration."""

from typing import Final
from uuid import UUID

DOMAIN: Final = "btalliance"

# Default mesh credentials
DEFAULT_MESH_NAME: Final = "Fulife"
DEFAULT_PASSWORD: Final = "2846"

# Standard Telink BLE Mesh UUIDs
SERVICE_UUID: Final = UUID("00010203-0405-0607-0809-0a0b0c0d1910")
START_SESSION_UUID: Final = UUID("00010203-0405-0607-0809-0a0b0c0d1914")
NOTIFY_UUID: Final = UUID("00010203-0405-0607-0809-0a0b0c0d1911")
COMMAND_UUID: Final = UUID("00010203-0405-0607-0809-0a0b0c0d1912")

# Command opcodes
COMMAND_ON_OFF: Final = 0xD0
COMMAND_SET_LUMINANCE: Final = 0xD2
COMMAND_SET_RGB_LUM: Final = 0xE2
COMMAND_SET_CT_LUM: Final = 0xE2
COMMAND_QUERY_STATUS: Final = 0xDA
COMMAND_SET_DATETIME: Final = 0xE4
COMMAND_QUERY_FIRMWARE: Final = 0xC7
NOTIFY_FIRMWARE: Final = 0xC8
FIRMWARE_UUID: Final = "00002a26-0000-1000-8000-00805f9b34fb"
DEFAULT_LONG_TERM_KEY: Final = bytes.fromhex("c0c1c2c3c4c5c6c7d8d9dadbdcdddedf")

# Notification opcodes
NOTIFY_LIGHT_STATUS: Final = 0xDC
NOTIFY_STATUS_RESPONSE: Final = 0xDB

# Command mode bytes
MODE_RGB: Final = 0x04
MODE_COLOR_TEMP: Final = 0x05

# Vendor ID
VENDOR_ID: Final = 0x1102

# Mesh addresses
BROADCAST_ADDRESS: Final = 0xFFFF
DEFAULT_MESH_ADDRESS: Final = 0x0001

# Connection parameters
MAX_CONNECTION_RETRIES: Final = 30
CONNECTION_TIMEOUT: Final = 1.5
LOGIN_TIMEOUT: Final = 1.0
DISCONNECT_TIMEOUT: Final = 0.3
RETRY_DELAY: Final = 0.1

# Mesh discovery
MESH_DISCOVERY_TIMEOUT: Final = 10.0  # seconds to wait for mesh device discovery
POLLING_INTERVAL: Final = 60  # seconds between status polling broadcasts

# Config flow
CONF_MESH_NAME: Final = "mesh_name"
CONF_PASSWORD: Final = "password"
CONF_GATEWAY_ADDRESS: Final = "gateway_address"
CONF_INFRASTRUCTURE_MESH_ADDRESSES: Final = "infrastructure_mesh_addresses"
CONF_DISCOVERED_LIGHT_MESH_ADDRESSES: Final = "discovered_light_mesh_addresses"
CONF_CLEANUP_UNVALIDATED_LIGHTS: Final = "cleanup_unvalidated_lights"
CONF_EXCLUDED_MESH_ADDRESSES: Final = "excluded_mesh_addresses"
CONF_EXCLUDED_MAC_ADDRESSES: Final = "excluded_mac_addresses"
CONF_DEVICE_METADATA: Final = "device_metadata"
CONF_ENROLLED_MESH_ADDRESSES: Final = "enrolled_mesh_addresses"
CONF_DISCOVERY_MODE: Final = "discovery_mode"
DISCOVERY_AUTOMATIC: Final = "automatic"
DISCOVERY_APPROVAL: Final = "approval"
DISCOVERY_PASSIVE: Final = "passive"
CONF_MESH_GROUPS: Final = "mesh_groups"
COMMAND_GROUP_MEMBERSHIP: Final = 0xD7
COMMAND_QUERY_GROUPS: Final = 0xDD
COMMAND_STORE_ANIMATION: Final = 0xFD
MODE_PLAY_ANIMATION: Final = 0x0A
CONF_ENTRY_TYPE: Final = "entry_type"
ENTRY_TYPE_POWER_TIMER: Final = "power_timer"
NOTIFY_GROUPS: Final = 0xD4

# BLE advertisement matching
FULIFE_MAC_PREFIXES: Final = ["FF:00:06:0E", "FF:05:01:0B"]
