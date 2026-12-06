import asyncio
import time
import logging
import requests
import argparse
import json
from functools import partial
import http.client
from dataclasses import dataclass
from bleak import BleakScanner
import yaml
from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings

# Think this is the same for all Shelly Blu 1 buttons
DEFAULT_SERVICE_UUID = "0000fcd2-0000-1000-8000-00805f9b34fb"

LOCKOUT = 2  # Number of seconds, ignore rest of a click-event burst
last_trigger_times = {}

# Telemetry-only broadcasts (no button object) arrive in bursts of ~30
# near-identical packets every few hours. Battery level barely moves
# between bursts, so we rate-limit how often we actually log it.
TELEMETRY_LOG_LOCKOUT = 60  # seconds
last_telemetry_log_times = {}

SHELLY_BLU1_OBJECT_ID = 0x3A  # BTHome object ID for Shelly BLU1 button event
PACKET_ID = 0x00
BATTERY_LEVEL_ID = 0x01

# BTHome v2 object id -> value byte-length, per bthome.io/format and Shelly's
# own BLU decoder scripts. Extend this if new object ids show up in logs.


@dataclass(frozen=True)
class ShellyObject:
    id: int
    name: str
    length: int

OBJECTS = [
    ShellyObject(PACKET_ID, "packet_id", 1),
    ShellyObject(BATTERY_LEVEL_ID, "battery", 1),
    ShellyObject(0xf0, "device_type_id", 2),
    ShellyObject(0xf1, "firmware_version", 4),
    ShellyObject(SHELLY_BLU1_OBJECT_ID, "event", 1),
]

BTHOME_OBJECT_LENGTHS = {obj.id: obj for obj in OBJECTS}

class ButtonConfiguration(BaseModel):
    mac_address: str
    service_uuid: str = Field(default=DEFAULT_SERVICE_UUID)
    single_click_endpoint: str | None = None
    double_click_endpoint: str | None = None
    long_click_endpoint: str | None = None
    battery_level_report_url: str | None = None

    @property
    def endpoints(self) -> dict:
        return {
            1: self.single_click_endpoint,
            2: self.double_click_endpoint,
            4: self.long_click_endpoint,
        }

    @model_validator(mode="after")
    def _require_an_endpoint(self):
        if all(value is None for value in self.endpoints.values()):
            raise ValueError(f"Button {self.mac_address} requires at least one of single_click_endpoint, double_click_endpoint or long_click_endpoint")
        return self


class Configuration(BaseSettings):
    buttons: list[ButtonConfiguration] = Field(min_length=1)
    capture_path: str | None = None
    log_level: str = Field(default="info")
    bleak_log_level: str = Field(default="info")
    http_log_level: int = Field(default=0)

    def button_for(self, mac_address: str) -> ButtonConfiguration | None:
        return next((b for b in self.buttons if b.mac_address == mac_address), None)

def parse_bthome(payload):
    """
    Walk a BTHome v2 service-data payload as a TLV sequence, yielding
    (object_id, value_bytes) pairs.

    Shelly BLU buttons include extra objects (pid, battery, etc.) in every
    advertisement, and continue beaconing with a "no click" button value
    between presses. Rather than assume the button object is at a fixed
    offset, we walk the whole sequence and pick it out by id.

    If we hit an object id with an unknown length, we can no longer know
    where the next field starts, so we stop walking. This is logged at
    debug (not warning) level since these are routine/expected diagnostic
    fields we simply haven't catalogued, not error conditions.
    """
    i = 1  # byte 0 is the BTHome device-info byte, not an object
    while i < len(payload):
        obj_id = payload[i]
        shelly_object = BTHOME_OBJECT_LENGTHS.get(obj_id)
        if shelly_object is None:
            logging.debug(
                f"Unrecognised object id {obj_id:#x} at offset {i}, "
                f"stopping parse of payload: {payload.hex()}"
            )
            return
        length = shelly_object.length
        value = payload[i + 1: i + 1 + length]
        if len(value) < length:
            logging.debug(
                f"Truncated value for object id {obj_id:#x}, "
                f"payload: {payload.hex()}"
            )
            return
        yield shelly_object.name, value
        i += 1 + length


def extract_button_event(payload):
    """
    Pure helper: given a raw BTHome payload (bytes), return a dict with
    whatever fields we could find:
        {"battery": int|None, "event": int|None}

    "event" is None if no button object was present (e.g. a pure
    telemetry/idle beacon), 0 if present but reporting "no click" (idle
    beacon between presses), or 1/2/3/4/... for an actual click type.

    Split out from the bleak callback so it can be unit tested directly
    against raw payload bytes without needing to fake bleak's
    device/advertisement_data objects.
    """

    fields = {
        "event": None,
        "battery": None,
        "packet_id": None
    }

    for obj_id, value in parse_bthome(payload):
        fields[obj_id] = value[0]

    return fields

def trigger(event, endpoints):
    url = endpoints.get(event)
    if not url:
        logging.info(f"No URL configured for event {event}, ignoring")
        return

    logging.info(f"Received event {event}, calling endpoint {url}")

    try:
        response = requests.post(url, timeout=3, verify=False)
        logging.info(f"Response code: {response.status_code}")
    except Exception:
        logging.exception(f"Exception invoking endpoint {url}")


def _capture_payload(path, device, advertisement_data, payload):
    """Append a raw sighting to a JSONL file for later replay/testing."""
    try:
        with open(path, "a") as f:
            f.write(json.dumps({
                "ts": time.time(),
                "mac": device.address,
                "name": device.name,
                "rssi": advertisement_data.rssi,
                "payload_hex": payload.hex(),
            }) + "\n")
    except Exception:
        logging.exception(f"Failed to write payload capture to {path}")

def _report_battery_level(level, url):
    try:
        button_battery_level = float(level)
        logging.info(f"Reporting battery level {button_battery_level} to {url}")
        try:
            response = requests.post(
                url,
                json={ "value": button_battery_level },
                timeout=10,
            )

            if not response.ok:
                logging.error(
                    "Failed to update battery level: HTTP %s - %s",
                    response.status_code,
                    response.text,
                )

        except requests.RequestException:
            logging.exception("Error sending battery level update")
    except (ValueError, TypeError):
        logging.info(f"Button battery level '{level}' is not a number, not reporting to Home Assistant")

def callback(config: Configuration, device, advertisement_data):

    # 1. MAC address check — cheapest, filters out all other devices
    button = config.button_for(device.address)
    if button is None:
        return

    # 2. Name sanity check
    if not device.name or not device.name.startswith("SBBT"):
        logging.warning(f"MAC matched but unexpected device name: {device.name}")
        return

    # 3. Service UUID check
    sd = advertisement_data.service_data
    if button.service_uuid not in sd:
        return

    payload = sd[button.service_uuid]

    if config.capture_path:
        _capture_payload(config.capture_path, device, advertisement_data, payload)

    # 4. Validate payload length
    if len(payload) < 2:
        logging.warning(f"Payload too short: {payload.hex()}")
        return

    # 5. Pull out battery/event fields by walking the TLV structure.
    #    Note: we now always parse before checking any lockout, because
    #    telemetry-only broadcasts (no button object) need their battery
    #    level logged regardless of the click lockout state below — the
    #    two lockouts are independent and gate different kinds of packets.
    parsed = extract_button_event(payload)
    event = parsed["event"]
    battery = parsed["battery"]

    if event is None:
        # No button-event object present — this is a telemetry-only
        # broadcast, not a click. Log the battery level, rate-limited
        # since these arrive in bursts of ~30 near-identical packets
        # every few hours and battery barely moves between bursts.
        now = time.time()
        if battery is not None and now - last_telemetry_log_times.get(device.address, 0) >= TELEMETRY_LOG_LOCKOUT:
            last_telemetry_log_times[device.address] = now
            logging.info(
                f"Telemetry from {device.address} ({device.name}) | "
                f"RSSI: {advertisement_data.rssi} | Battery: {battery}%"
            )
            if button.battery_level_report_url:
                _report_battery_level(battery, button.battery_level_report_url)
        return

    # 6. Click lockout — a button object is present (either a real click
    #    or an idle "no click" beacon). Bail early on repeats within the
    #    window before doing anything further.
    now = time.time()
    if now - last_trigger_times.get(device.address, 0) < LOCKOUT:
        return

    # 8. Validate event value is one we recognise
    if event not in button.endpoints:
        logging.warning(f"Unknown event value: {event}, ignoring")
        return

    last_trigger_times[device.address] = now

    logging.info(
        f"Packet from {device.address} ({device.name}) | "
        f"RSSI: {advertisement_data.rssi} | "
        f"Payload: {payload.hex()} | "
        f"Battery: {battery} | "
        f"Event: {event}"
    )
    trigger(event, button.endpoints)


def parse_arguments():
    parser = argparse.ArgumentParser(description="Bluetooth button listener")

    parser.add_argument(
        "--conf",
        default="config.yaml",
    )

    args = parser.parse_args()

    with open(args.conf) as f:
        return Configuration(**yaml.safe_load(f))


def configure_logging(config: Configuration):
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    logging.getLogger("bleak").setLevel(getattr(logging, config.bleak_log_level.upper(), logging.INFO))
    http.client.HTTPConnection.debuglevel = config.http_log_level


async def main():
    config = parse_arguments()
    configure_logging(config)

    callback_partial = partial(callback, config)
    for button in config.buttons:
        logging.info(f"Listening for button {button.mac_address} with service {button.service_uuid}, endpoints: {button.endpoints}")
    if config.capture_path:
        logging.info(f"Capturing raw payloads to {config.capture_path}")

    scanner = BleakScanner(callback_partial)
    await scanner.start()

    while True:
        await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())