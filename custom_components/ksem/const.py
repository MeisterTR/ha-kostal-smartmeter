"""Constants of the Kostal Smartmeter integration."""

from datetime import timedelta

DOMAIN = "ksem"

SMARTMETER_INTERVAL = timedelta(seconds=30)
WALLBOX_INTERVAL = timedelta(seconds=30)
MODBUS_INTERVAL = timedelta(seconds=10)
