# Bluetooth button

Allows a Raspberry Pi Zero W to act as a hub for the Shelly BLU Button Tough 1.

Listens for single, double and long click events, and sends an HTTP POST request to the configured endpoints based on the click type.

## Installation on Raspberry Pi

On development machine:
```
script/deploy/copy_to_pi.sh
```

On pi:

```
sudo rfkill unblock bluetooth

sudo apt install python3-pip -y

cd /home/pi/bluetooth-button
python3 -m venv .venv
source .venv/bin/activate

.venv/bin/pip install . # this will take about 30 minutes
```

Create `config.yaml`:

```yaml
buttons:
  - mac_address: "2A29D152-F572-30A8-DADA-ADAC88736594"
    single_click_endpoint: "http://0.0.0.0:8080/audio/stop"
    double_click_endpoint:
    long_click_endpoint:
    service_uuid: "0000fcd2-0000-1000-8000-00805f9b34fb" # optional
    battery_level_report_url: "http://homeassistant.local:8123/api/webhook/my-button-battery-level" # optional
capture_path: payloads.jsonl # optional
log_level: info
bleak_log_level: warning
http_log_level: 0 # 0 for disabled or 1 for enabled
```

Start listening:
```
.venv/bin/python btb/listen.py --conf config.yaml
```

## Building the wheel

On dev machine:
```shell
cd bluetooth-button
script/deploy/copy_to_pi.sh
```

On raspberry pi:
```shell
cd /home/pi/bluetooth-button
python3 -m venv buildenv
source buildenv/bin/activate
pip install --upgrade pip setuptools wheel build
python -m build --wheel --outdir wheelhouse # This will take 30+ minutes
```

On dev machine:

```shell
dist
```

## Running tests

```
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest tests/test_listen.py
```