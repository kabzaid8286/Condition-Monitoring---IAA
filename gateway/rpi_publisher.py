#!/usr/bin/env python3
"""
Raspberry Pi 5 / PC Condition Monitoring Telemetry Gateway
Condition Monitoring App — IAA / HS Aalen

Publishes real-time high-frequency sensor telemetry to the Eclipse Mosquitto MQTT broker.
Supports:
  1. Serial USB Mode (Seeed Studio XIAO with Vibration + Temp Probe + Coin-Cell Battery)
  2. Bluetooth Low Energy (BLE) Wireless Mode (Seeed Studio XIAO over Nordic UART Service)
  3. Mathematical Simulation Mode (Offline / Testing fallback)
"""

import time
import os
import json
import random
import math
import argparse
import datetime
import glob
import asyncio
import struct
import zlib
try:
    from raw_writer import RawBurstWriter
except ImportError:
    from gateway.raw_writer import RawBurstWriter
import paho.mqtt.client as mqtt

from zoneinfo import ZoneInfo
import zlib
from raw_writer import RawBurstWriter
NUS_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_TX_CHAR_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
NUS_RX_CHAR_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"

# Per-sensor active control & SD storage settings
# Strict Admin Control: Nodes do NOT stream packets until admin explicitly starts them in Test Design
_active_streaming_nodes = set()
_configured_sampling_rates = {}
_latest_spectrum = {}
_raw_burst_buffers = {}

def _process_raw_frame(asset_id, frame_bytes, raw_dir):
    if len(frame_bytes) < 24:
        return
    pay_len = frame_bytes[5]
    if len(frame_bytes) < 24 + pay_len:
        return
    crc_calc = zlib.crc32(frame_bytes[:20 + pay_len]) & 0xFFFFFFFF
    crc_recv = struct.unpack_from("<I", frame_bytes, 20 + pay_len)[0]
    if crc_calc != crc_recv:
        return
    burst_id, seq, total_seqs, rate_hz, scale_lsb, dropped = struct.unpack_from("<HHHHHI", frame_bytes, 6)
    key = (asset_id, burst_id)
    entry = _raw_burst_buffers.setdefault(key, {"total": total_seqs, "rate": rate_hz, "scale": scale_lsb, "dropped": dropped, "frames": {}})
    entry["frames"][seq] = bytes(frame_bytes[20:20 + pay_len])
    if len(entry["frames"]) == total_seqs:
        writer = RawBurstWriter(raw_dir, asset_id, rate_hz, 9.80665 / float(scale_lsb or 2000))
        scale_ms2 = 9.80665 / float(scale_lsb or 2000)
        ts_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
        csv_dir = os.path.join(raw_dir, asset_id)
        os.makedirs(csv_dir, exist_ok=True)
        csv_path = os.path.join(csv_dir, f"burst_{ts_str}_{rate_hz}Hz.csv")
        dt_us = 1000000.0 / float(rate_hz or 8000)
        sample_idx = 0
        with open(csv_path, "w", encoding="utf-8") as cf:
            cf.write("timestamp_us,x_ms2,y_ms2,z_ms2\n")
            for s in range(total_seqs):
                chunk = entry["frames"][s]
                writer.write_samples(chunk, dropped=dropped if s == 0 else 0)
                for off in range(0, len(chunk), 6):
                    x, y, z = struct.unpack_from("<hhh", chunk, off)
                    cf.write(f"{int(sample_idx * dt_us)},{x * scale_ms2:.6f},{y * scale_ms2:.6f},{z * scale_ms2:.6f}\n")
                    sample_idx += 1
        writer.close()
        del _raw_burst_buffers[key]
        print(f"💾 [RAW BURST] Saved {asset_id} burst={burst_id} ({sample_idx} samples @ {rate_hz} Hz) to {csv_path}")

def _handle_spectrum_packet(asset_id, spec, raw_dir):
    _latest_spectrum[asset_id] = {
        "meas_hz": int(spec.get("meas_hz", 8000)),
        "win_us": int(spec.get("win_us", 0)),
        "fft_us": int(spec.get("fft_us", 0)),
        "invalid_win": int(spec.get("invalid_win", 0)),
        "axis": str(spec.get("axis", "Z")),
        "db_floor": int(spec.get("db_floor", -60)),
        "db_ref": float(spec.get("db_ref", 10.0)),
        "rms": float(spec.get("rms", 0.0)),
        "peak": float(spec.get("peak", 0.0)),
        "bins": spec.get("bins", []),
    }
    try:
        out_dir = os.path.join(raw_dir, asset_id)
        os.makedirs(out_dir, exist_ok=True)
        csv_path = os.path.join(out_dir, "spectrum_log.csv")
        write_hdr = not os.path.exists(csv_path)
        with open(csv_path, "a", encoding="utf-8") as f:
            if write_hdr:
                f.write("utc_ts,asset_id,meas_hz,win_us,fft_us,invalid_win,axis,db_floor,db_ref,rms,peak,bins\n")
            ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
            s = _latest_spectrum[asset_id]
            f.write(f"{ts},{asset_id},{s['meas_hz']},{s['win_us']},{s['fft_us']},{s['invalid_win']},{s['axis']},{s['db_floor']},{s['db_ref']},{s['rms']},{s['peak']},\"{json.dumps(s['bins'])}\"\n")
    except Exception as e:
        print(f"⚠️ [Spectrum CSV] Failed to write: {e}")
_configured_duty_cycles = {}
_duty_cycle_start = {}
_asset_to_ble_address = {}
_sdcard_storage_enabled = True
_sdcard_mount_dir = "sdcard_data"
_raw_dir = os.path.expanduser("~/CM_Data")
_raw_writers = {}
_known_ble_addresses = {}
_throughput_test_mode = False
_active_serial_conn = None
_active_ble_clients = {}
_gateway_event_loop = None

def save_to_sdcard(asset_id: str, payload: dict):
    """
    Write genuine 2 Hz summary telemetry and PT100 temperature to CSV.
    No interpolation or synthetic noise is ever generated.
    """
    global _sdcard_storage_enabled, _sdcard_mount_dir
    if not _sdcard_storage_enabled:
        return
    try:
        import os
        import csv

        sensors = payload.get("sensors", {})
        burst_state = sensors.get("burst_state", "active")
        if burst_state == "sleep":
            return

        cet_tz = ZoneInfo("Europe/Berlin")
        now = datetime.datetime.now(cet_tz)
        today_str = now.strftime("%Y%m%d")
        test_dir = os.path.join(_sdcard_mount_dir, f"test_{asset_id}_{today_str}")
        vib_dir = os.path.join(test_dir, "vibration_acceleration")
        temp_dir = os.path.join(test_dir, "temperature")
        os.makedirs(vib_dir, exist_ok=True)
        os.makedirs(temp_dir, exist_ok=True)

        burst_time_str = now.strftime("%Y%m%d_%H%M")
        vib_csv = os.path.join(vib_dir, f"summary_2hz_{burst_time_str}.csv")
        vib_exists = os.path.isfile(vib_csv)
        with open(vib_csv, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if not vib_exists:
                writer.writerow([
                    "timestamp", "asset_id", "source", "sample_rate_hz",
                    "accel_x_ms2", "accel_y_ms2", "accel_z_ms2", "accel_g", "rpm"
                ])
            writer.writerow([
                now.isoformat(),
                asset_id,
                "summary_2Hz",
                sensors.get("sample_rate_hz", 0),
                sensors.get("accel_x", 0.0),
                sensors.get("accel_y", 0.0),
                sensors.get("accel_z", 0.0),
                sensors.get("accel_g", 0.0),
                sensors.get("rpm", 0.0)
            ])

        temp_csv = os.path.join(temp_dir, f"temp_{burst_time_str}.csv")
        temp_exists = os.path.isfile(temp_csv)
        with open(temp_csv, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if not temp_exists:
                writer.writerow(["timestamp", "asset_id", "temp_celsius", "battery_pct"])
            writer.writerow([
                now.isoformat(),
                asset_id,
                sensors.get("temperature", 0.0),
                sensors.get("battery_pct", 100)
            ])
    except Exception:
        pass

# Default Configuration
DEFAULT_BROKER_HOST = "localhost"
DEFAULT_BROKER_PORT = 1883
DEFAULT_INTERVAL_SEC = 1.0
DEFAULT_GATEWAY_ID = "rpi5-iaa-node-01"
DEFAULT_BAUD_RATE = 115200

ASSET_BASELINES = {
    "test-rig-a": {"name": "Test Rig A", "basevib": 0.0024, "basetemp": 45.0, "baserpm": 1480.0},
}

# Per-sensor velocity tracking for numerical derivative (acceleration a = dv / dt)
_velocity_history = {}

def process_sensor_kinematics(asset_id, raw_vx, raw_vy, explicit_ax=None, explicit_ay=None, sample_rate_hz=12800):
    """
    Standardize vibration kinematics:
    1. Converts velocity from mm/s to m/s (if incoming value > 0.05, it is in mm/s -> divide by 1000).
    2. Computes acceleration as the numerical derivative of velocity: a = dv/dt (in m/s^2).
    3. Retains 12.8 kHz sampling rate capability metadata.
    """
    now = time.time()
    
    # Unit conversion: mm/s -> m/s
    vx_ms = (float(raw_vx) / 1000.0) if float(raw_vx) > 0.05 else float(raw_vx)
    vy_ms = (float(raw_vy) / 1000.0) if float(raw_vy) > 0.05 else float(raw_vy)
    
    # Derivative of velocity with respect to time to get acceleration
    hist = _velocity_history.get(asset_id)
    if explicit_ax is not None and explicit_ay is not None:
        ax = float(explicit_ax)
        ay = float(explicit_ay)
    elif hist:
        dt = max(0.005, now - hist["timestamp"])
        ax = (vx_ms - hist["vx"]) / dt
        ay = (vy_ms - hist["vy"]) / dt
    else:
        # Initial estimate based on 1X harmonic acceleration: a = v * 2*pi*f (~25 Hz fundamental)
        ax = vx_ms * 2.0 * math.pi * 25.0
        ay = vy_ms * 2.0 * math.pi * 25.0
        
    _velocity_history[asset_id] = {"vx": vx_ms, "vy": vy_ms, "timestamp": now}
    
    return {
        "vibration_x": round(vx_ms, 6),
        "vibration_y": round(vy_ms, 6),
        "accel_x": round(ax, 3),
        "accel_y": round(ay, 3),
        "accel_g": round(ax / 9.80665, 3),
        "sample_rate_hz": sample_rate_hz
    }


def find_serial_port():
    """Auto-detect connected USB microcontroller ports across macOS and Linux"""
    patterns = [
        "/dev/cu.usbmodem*",
        "/dev/tty.usbmodem*",
        "/dev/cu.usbserial*",
        "/dev/ttyACM*",
        "/dev/ttyUSB*"
    ]
    detected = []
    for pattern in patterns:
        detected.extend(glob.glob(pattern))
    return detected[0] if detected else None


class SensorReader:
    """Interface for sensor reading (Serial USB from XIAO, or Simulated)"""

    def __init__(self, mode="simulation", asset_id="test-rig-a", port=None, baud=DEFAULT_BAUD_RATE):
        self.mode = mode
        self.asset_id = asset_id
        self.port = port
        self.baud = baud
        self.ticks = 0
        self.baseline = ASSET_BASELINES.get(asset_id, ASSET_BASELINES["test-rig-a"])
        self.serial_conn = None
        self.last_reading = None

        if self.mode == "serial":
            self._init_serial()

    def _init_serial(self):
        """Initialize USB serial connection to Seeed Studio XIAO with resilient auto-reconnect"""
        import serial
        while True:
            target_port = self.port or find_serial_port()
            if not target_port:
                print("Waiting for Seeed Studio XIAO USB connection (retrying in 2s)...")
                time.sleep(2)
                continue
            
            try:
                print(f"Opening USB Serial port: {target_port} at {self.baud} baud...")
                self.serial_conn = serial.Serial(target_port, self.baud, timeout=2.0)
                time.sleep(1.5)  # Allow DTR / board reset to stabilize
                print(f"Connected to Seeed Studio XIAO on {target_port}")
                return
            except Exception as err:
                print(f"Unable to open {target_port}: {err}. Retrying in 2s...")
                time.sleep(2)

    def read_telemetry(self):
        """Read sensor data from Serial hardware or simulation model"""
        if self.mode == "serial":
            return self._read_serial()
        return self._read_simulated()

    def _read_serial(self):
        """Read and parse line-by-line JSON payload from Seeed Studio XIAO"""
        while True:
            try:
                line = self.serial_conn.readline().decode('utf-8', errors='replace').strip()
                if not line:
                    continue
                if line.startswith("{") and line.endswith("}"):
                    data = json.loads(line)
                    if data.get("burst_state") == "sleep":
                        if self.last_reading:
                            sleep_reading = dict(self.last_reading)
                            sleep_reading["burst_state"] = "sleep"
                            return sleep_reading
                        continue

                    if "vibration_x" in data or "vib_x" in data or "vx" in data:
                        asset_id = str(data.get("asset_id") or data.get("id") or self.asset_id).strip()
                        asset_name = str(data.get("name") or data.get("asset_name") or asset_id.replace('-', ' ').title()).strip()
                        raw_vx = float(data.get("vibration_x") if data.get("vibration_x") is not None else data.get("vx", data.get("vib_x", 0.0)))
                        raw_vy = float(data.get("vibration_y") if data.get("vibration_y") is not None else data.get("vy", data.get("vib_y", 0.0)))
                        explicit_ax = data.get("accel_x") or data.get("ax")
                        explicit_ay = data.get("accel_y") or data.get("ay")
                        kinematics = process_sensor_kinematics(asset_id, raw_vx, raw_vy, explicit_ax, explicit_ay)

                        reading = {
                            "vibration_x": kinematics["vibration_x"],
                            "vibration_y": kinematics["vibration_y"],
                            "accel_x": kinematics["accel_x"],
                            "accel_y": kinematics["accel_y"],
                            "accel_g": kinematics["accel_g"],
                            "temperature": float(data.get("temperature") if data.get("temperature") is not None else data.get("temp", data.get("t", 0.0))),
                            "rpm": float(data["rpm"]) if "rpm" in data else 0.0,
                            "battery_pct": int(data.get("battery_pct") if data.get("battery_pct") is not None else data.get("bat", data.get("battery", 100))),
                            "sample_rate_hz": kinematics["sample_rate_hz"],
                            "burst_state": str(data.get("burst_state", "active")),
                            "_asset_id": asset_id,
                            "_asset_name": asset_name
                        }
                        self.last_reading = reading
                        return reading
                else:
                    print(f"[XIAO LOG] {line}")
            except (json.JSONDecodeError, ValueError) as err:
                print(f"[SERIAL-WARN] Incomplete packet ({err}): {line}")
            except Exception as e:
                print(f"[SERIAL-ERR] Connection lost: {e}")
                time.sleep(2)
                self._init_serial()

    def _read_simulated(self):
        self.ticks += 1
        t = self.ticks
        base = self.baseline

        # Trigger occasional intermittent vibration spike for anomaly testing
        is_spike = (t % 120 >= 115)

        vib_x_ms = round(max(0.0001, base["basevib"] + math.sin(t * 0.05) * 0.0004 + (0.008 if is_spike else 0.0) + random.uniform(-0.00015, 0.00015)), 6)
        vib_y_ms = round(max(0.0001, (base["basevib"] * 0.55) + math.cos(t * 0.04) * 0.00025 + (0.0045 if is_spike else 0.0) + random.uniform(-0.0001, 0.0001)), 6)
        kinematics = process_sensor_kinematics(self.asset_id, vib_x_ms, vib_y_ms)
        temp = round(max(15.0, base["basetemp"] + math.sin(t * 0.02) * 1.5 + (2.0 if is_spike else 0.0) + random.uniform(-0.3, 0.3)), 2)
        rpm = round(max(100.0, base["baserpm"] + math.sin(t * 0.03) * 12.0 + random.uniform(-3.0, 3.0)), 1)

        return {
            "vibration_x": kinematics["vibration_x"],
            "vibration_y": kinematics["vibration_y"],
            "accel_x": kinematics["accel_x"],
            "accel_y": kinematics["accel_y"],
            "accel_g": kinematics["accel_g"],
            "temperature": temp,
            "rpm": rpm,
            "battery_pct": 98,
            "sample_rate_hz": kinematics["sample_rate_hz"],
            "burst_state": "active"
        }


async def run_ble_mode(mqtt_client, args):
    """
    Asynchronous Bluetooth Low Energy (BLE) ingestion loop.
    Scans for nearby Seeed Studio XIAO sensor nodes advertising Nordic UART Service (NUS),
    connects wirelessly, and publishes live telemetry packets to Mosquitto MQTT.
    """
    from bleak import BleakScanner, BleakClient

    print("📡 [BLE Gateway] Starting Bluetooth LE multi-node wireless receiver...")
    print(f"Targeting devices advertising 'IAA-*' or Nordic UART Service ({NUS_SERVICE_UUID})")

    connected_addresses = set()

    async def handle_device_connection(device):
        address = device.address
        name = device.name or "IAA-Sensor"
        connected_addresses.add(address)
        line_buffer = ""

        def handle_rx(_: int, data: bytearray):
            nonlocal line_buffer
            text = data.decode("utf-8", errors="replace")
            line_buffer += text
            while "\n" in line_buffer:
                line, line_buffer = line_buffer.split("\n", 1)
                line = line.strip()
                if not line:
                    continue
                if line.startswith("{") and line.endswith("}"):
                    try:
                        payload_json = json.loads(line)
                        if "meas_hz" in payload_json and "bins" in payload_json:
                            ble_asset = f"xiao-{name.split('-')[-1].lower()}" if "-" in name else str(args.asset)
                            _handle_spectrum_packet(ble_asset, payload_json, args.raw_dir)
                            continue
                        if payload_json.get("burst_state") == "sleep":
                            print(f"💤 [BLE] {name} entering low-power sleep for duty cycle.")
                            continue

                        asset_id = str(payload_json.get("asset_id") or payload_json.get("id") or args.asset).strip()
                        asset_name = str(payload_json.get("name") or payload_json.get("asset_name") or asset_id.replace("-", " ").title()).strip()

                        # Map asset_id to hardware Bluetooth device address for targeted control routing
                        global _asset_to_ble_address
                        if asset_id and address:
                            _asset_to_ble_address[asset_id] = address

                        # Strict Admin Control: Only stream if explicitly activated in Test Design (unless --auto-record is active)
                        global _active_streaming_nodes, _last_standby_announce_time, _configured_duty_cycles, _duty_cycle_start
                        if not getattr(args, 'auto_record', False) and asset_id not in _active_streaming_nodes:
                            now_ts = time.time()
                            if (now_ts - _last_standby_announce_time.get(asset_id, 0.0)) >= 5.0 and mqtt_client and mqtt_client.is_connected():
                                _last_standby_announce_time[asset_id] = now_ts
                                standby_msg = {
                                    "asset_id": asset_id,
                                    "asset_name": asset_name,
                                    "name": asset_name,
                                    "gateway_id": args.gateway_id,
                                    "transport": "ble",
                                    "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                    "sensors": {"burst_state": "standby", "sample_rate_hz": int(payload_json.get("rate") or payload_json.get("sampling_rate") or 12800)},
                                    "quality": 100
                                }
                                mqtt_client.publish(f"sensors/{asset_id}/telemetry", json.dumps(standby_msg), qos=0)
                                print(f"📡 [BLE Discovery] Announced '{asset_id}' ({asset_name}) to dashboard in standby.")
                            continue

                        # Enforce 10s Burst / 20s Sleep duty cycle synchronized to first packet of each burst
                        if _configured_duty_cycles.get(asset_id) == "every_30s":
                            now_dc = time.time()
                            start_t = _duty_cycle_start.get(asset_id)
                            if start_t is None or (now_dc - start_t) >= 25.0:
                                start_t = now_dc
                                _duty_cycle_start[asset_id] = start_t
                            if (now_dc - start_t) > 10.2:
                                continue
                        if not hasattr(handle_rx, "_logged"):
                            handle_rx._logged = True
                            print(f"🔍 [BLE RAW PACKET] {line}")
                        raw_vx = float(payload_json.get("vibration_x") if payload_json.get("vibration_x") is not None else payload_json.get("vx", payload_json.get("vib_x", 0.0)))
                        raw_vy = float(payload_json.get("vibration_y") if payload_json.get("vibration_y") is not None else payload_json.get("vy", payload_json.get("vib_y", 0.0)))
                        explicit_ax = payload_json.get("accel_x") or payload_json.get("ax")
                        explicit_ay = payload_json.get("accel_y") or payload_json.get("ay")
                        explicit_az = payload_json.get("accel_z") or payload_json.get("az") or 0.0
                        configured_rate = _configured_sampling_rates.get(asset_id)
                        packet_rate = int(configured_rate or payload_json.get("rate") or payload_json.get("sampling_rate") or 12800)
                        kinematics = process_sensor_kinematics(asset_id, raw_vx, raw_vy, explicit_ax, explicit_ay, sample_rate_hz=packet_rate)

                        readings = {
                            "vibration_x": kinematics["vibration_x"],
                            "vibration_y": kinematics["vibration_y"],
                            "accel_x": kinematics["accel_x"],
                            "accel_y": kinematics["accel_y"],
                            "accel_z": round(float(explicit_az), 4),
                            "accel_g": kinematics["accel_g"],
                            "temperature": float(payload_json.get("temperature") if payload_json.get("temperature") is not None else payload_json.get("temp", payload_json.get("t", 0.0))),
                            "rpm": float(payload_json["rpm"]) if "rpm" in payload_json else 0.0,
                            "battery_pct": int(payload_json.get("battery_pct") if payload_json.get("battery_pct") is not None else payload_json.get("bat", payload_json.get("b", 100))),
                            "sample_rate_hz": kinematics["sample_rate_hz"],
                            "burst_state": str(payload_json.get("burst_state", "active"))
                        }
                        if asset_id in _latest_spectrum:
                            readings["spectrum"] = _latest_spectrum[asset_id]

                        topic = f"sensors/{asset_id}/telemetry"
                        msg = {
                            "asset_id": asset_id,
                            "asset_name": asset_name,
                            "name": asset_name,
                            "gateway_id": args.gateway_id,
                            "transport": "ble",
                            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                            "sensors": readings,
                            "quality": 100
                        }
                        try:
                            if mqtt_client and getattr(mqtt_client, 'is_connected', lambda: False)():
                                mqtt_client.publish(topic, json.dumps(msg), qos=0)
                        except Exception:
                            pass
                        save_to_sdcard(asset_id, msg)
                        print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] [BLE-WIRELESS] [{asset_id} ({asset_name})] VelX: {readings['vibration_x']:.4f} m/s | AccelX: {readings['accel_x']:.2f} m/s² | Temp: {readings['temperature']:.1f} °C | RPM: {readings['rpm']:.0f} | Battery: {readings['battery_pct']}% (12.8 kHz)")
                    except Exception as err:
                        print(f"[BLE-WARN] Incomplete JSON packet ({err}): {line}")
                else:
                    print(f"[BLE LOG] {line}")

        try:
            print(f"🔗 [BLE] Connecting wirelessly to {name} ({address})...")
            async with BleakClient(address) as client:
                print(f"✅ [BLE] Connected wirelessly to {name}!")
                rx_char = None
                for service in client.services:
                    for char in service.characteristics:
                        if char.uuid.lower() == NUS_RX_CHAR_UUID.lower():
                            rx_char = char
                            break
                global _active_ble_clients
                _active_ble_clients[address] = (client, rx_char)
                await client.start_notify(NUS_TX_CHAR_UUID, handle_rx)
                print(f"📥 [BLE] Subscribed to {name} Nordic UART stream. Streaming live...")

                while client.is_connected:
                    await asyncio.sleep(1)

            print(f"⚠️ [BLE] Disconnected from wireless node {name}.")
        except Exception as e:
            print(f"[BLE-ERR] Connection error on {name}: {e}")
        finally:
            connected_addresses.discard(address)

    tasks = set()
    while True:
        try:
            # Clean up finished tasks
            tasks = {t for t in tasks if not t.done()}

            # Scan for advertising sensor nodes not yet connected
            devices = await BleakScanner.discover(timeout=4.0, return_adv=True)
            for d, adv in devices.values():
                name = d.name or adv.local_name or ""
                uuids = [u.lower() for u in (adv.service_uuids or [])]
                if (name.startswith("IAA-") or NUS_SERVICE_UUID in uuids) and d.address not in connected_addresses:
                    print(f"🎯 [BLE] Discovered new wireless sensor: '{name}' ({d.address}) RSSI: {adv.rssi} dBm")
                    task = asyncio.create_task(handle_device_connection(d))
                    tasks.add(task)

            await asyncio.sleep(2)
        except asyncio.CancelledError:
            break
        except Exception as e:
            print(f"[BLE-SCAN-ERR] Scan loop error: {e}. Retrying in 3s...")
            await asyncio.sleep(3)


async def run_serial_worker(mqtt_client, args):
    """
    Asynchronous USB Serial ingestion worker.
    Continuously checks for connected Seeed Studio XIAO microcontrollers on USB,
    reads line-by-line JSON telemetry, processes kinematics, and publishes to MQTT.
    """
    import serial
    print("🔌 [Serial Gateway] Monitoring for Seeed Studio XIAO USB connections...")
    
    while True:
        target_port = args.serial_port or find_serial_port()
        if not target_port:
            await asyncio.sleep(2)
            continue

        try:
            print(f"🔌 [Serial Gateway] Detected microcontroller on {target_port}. Connecting at {args.baud} baud...")
            ser = serial.Serial(target_port, args.baud, timeout=1.0)
            global _active_serial_conn
            _active_serial_conn = ser
            await asyncio.sleep(1.0)
            print(f"✅ [Serial Gateway] Connected to Seeed Studio XIAO on {target_port}!")

            loop = asyncio.get_running_loop()
            while True:
                line = await loop.run_in_executor(None, ser.readline)
                if not line:
                    await asyncio.sleep(0.01)
                    continue

                line_str = line.decode('utf-8', errors='replace').strip()
                if not line_str:
                    continue

                if line_str.startswith("{") and line_str.endswith("}"):
                    try:
                        data = json.loads(line_str)
                        if "meas_hz" in data and "bins" in data:
                            _handle_spectrum_packet(str(data.get("asset_id") or args.asset).strip(), data, args.raw_dir)
                            continue
                        if data.get("burst_state") == "sleep":
                            continue

                        asset_id = str(data.get("asset_id") or data.get("id") or args.asset).strip()
                        asset_name = str(data.get("name") or data.get("asset_name") or asset_id.replace('-', ' ').title()).strip()

                        # Strict Admin Control: Only stream if explicitly activated in Test Design (unless --auto-record is active)
                        global _active_streaming_nodes, _last_standby_announce_time, _configured_duty_cycles, _duty_cycle_start
                        if not getattr(args, 'auto_record', False) and asset_id not in _active_streaming_nodes:
                            now_ts = time.time()
                            if (now_ts - _last_standby_announce_time.get(asset_id, 0.0)) >= 5.0 and mqtt_client and mqtt_client.is_connected():
                                _last_standby_announce_time[asset_id] = now_ts
                                standby_msg = {
                                    "asset_id": asset_id,
                                    "asset_name": asset_name,
                                    "name": asset_name,
                                    "gateway_id": args.gateway_id,
                                    "transport": "ble",
                                    "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                    "sensors": {"burst_state": "standby", "sample_rate_hz": int(payload_json.get("rate") or payload_json.get("sampling_rate") or 12800)},
                                    "quality": 100
                                }
                                mqtt_client.publish(f"sensors/{asset_id}/telemetry", json.dumps(standby_msg), qos=0)
                                print(f"📡 [BLE Discovery] Announced '{asset_id}' ({asset_name}) to dashboard in standby.")
                            continue

                        # Enforce 10s Burst / 20s Sleep duty cycle synchronized to first packet of each burst
                        if _configured_duty_cycles.get(asset_id) == "every_30s":
                            now_dc = time.time()
                            start_t = _duty_cycle_start.get(asset_id)
                            if start_t is None or (now_dc - start_t) >= 25.0:
                                start_t = now_dc
                                _duty_cycle_start[asset_id] = start_t
                            if (now_dc - start_t) > 10.2:
                                continue
                        raw_vx = float(data.get("vibration_x") if data.get("vibration_x") is not None else data.get("vx", data.get("vib_x", 0.0)))
                        raw_vy = float(data.get("vibration_y") if data.get("vibration_y") is not None else data.get("vy", data.get("vib_y", 0.0)))
                        explicit_ax = data.get("accel_x") or data.get("ax")
                        explicit_ay = data.get("accel_y") or data.get("ay")
                        configured_rate = _configured_sampling_rates.get(asset_id)
                        packet_rate = int(data.get("rate") or data.get("sampling_rate") or configured_rate or 12800)
                        kinematics = process_sensor_kinematics(asset_id, raw_vx, raw_vy, explicit_ax, explicit_ay, sample_rate_hz=packet_rate)

                        readings = {
                            "vibration_x": kinematics["vibration_x"],
                            "vibration_y": kinematics["vibration_y"],
                            "accel_x": kinematics["accel_x"],
                            "accel_y": kinematics["accel_y"],
                            "accel_g": kinematics["accel_g"],
                            "temperature": float(data.get("temperature") if data.get("temperature") is not None else data.get("temp", data.get("t", 0.0))),
                            "rpm": float(data["rpm"]) if "rpm" in data else 0.0,
                            "battery_pct": int(data.get("battery_pct") if data.get("battery_pct") is not None else data.get("bat", data.get("battery", 100))),
                            "sample_rate_hz": kinematics["sample_rate_hz"],
                            "burst_state": str(data.get("burst_state", "active"))
                        }
                        if asset_id in _latest_spectrum:
                            readings["spectrum"] = _latest_spectrum[asset_id]

                        topic = f"sensors/{asset_id}/telemetry"
                        payload = {
                            "asset_id": asset_id,
                            "asset_name": asset_name,
                            "name": asset_name,
                            "gateway_id": args.gateway_id,
                            "transport": "usb_serial",
                            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                            "sensors": readings,
                            "quality": 100
                        }
                        try:
                            if mqtt_client and getattr(mqtt_client, 'is_connected', lambda: False)():
                                mqtt_client.publish(topic, json.dumps(payload), qos=0)
                        except Exception:
                            pass
                        save_to_sdcard(asset_id, payload)
                        print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] [USB-SERIAL] [{asset_id} ({asset_name})] VelX: {readings['vibration_x']:.4f} m/s | AccelX: {readings['accel_x']:.2f} m/s² | Temp: {readings['temperature']:.1f} °C | RPM: {readings['rpm']:.0f} | Battery: {readings['battery_pct']}% (12.8 kHz)")
                    except Exception as err:
                        print(f"[SERIAL-WARN] Incomplete packet ({err}): {line_str}")
                else:
                    print(f"[XIAO LOG] {line_str}")
        except Exception as e:
            print(f"[SERIAL-ERR] Connection lost on {target_port}: {e}. Retrying in 2s...")
            await asyncio.sleep(2)


async def run_auto_mode(mqtt_client, args):
    """
    Concurrent Auto Mode: Runs both USB Serial detection and BLE Wireless ingestion simultaneously.
    Allows zero-configuration hardware connectivity (cable or battery).
    """
    print("🚀 [Gateway] Starting Auto Dual Mode (USB Serial + BLE Wireless Ingestion)...")
    global _gateway_event_loop
    _gateway_event_loop = asyncio.get_running_loop()
    await asyncio.gather(
        run_serial_worker(mqtt_client, args),
        run_ble_mode(mqtt_client, args)
    )


def main():
    parser = argparse.ArgumentParser(description="Raspberry Pi 5 / PC Condition Monitoring Telemetry Gateway")
    parser.add_argument("--host", default=DEFAULT_BROKER_HOST, help="MQTT Broker Host (default: localhost)")
    parser.add_argument("--port", type=int, default=DEFAULT_BROKER_PORT, help="MQTT Broker Port (default: 1883)")
    parser.add_argument("--asset", default="", help="Monitored Asset ID fallback (auto-detected from microcontroller)")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SEC, help="Publish interval in seconds (default: 1.0)")
    parser.add_argument("--mode", default="auto", choices=["auto", "ble", "serial", "simulation"], help="Data mode: 'auto' (Concurrent USB Serial + BLE), 'ble' (Wireless Bluetooth), 'serial' (USB only), or 'simulation'")
    parser.add_argument("--serial-port", default=None, help="Explicit USB serial port (e.g. /dev/cu.usbmodem1101 or /dev/ttyACM0). Auto-detects if omitted.")
    parser.add_argument("--baud", type=int, default=DEFAULT_BAUD_RATE, help="Serial baud rate (default: 115200)")
    parser.add_argument("--gateway-id", default=DEFAULT_GATEWAY_ID, help="Gateway identifier")
    parser.add_argument("--auto-record", action="store_true", default=False, help="Autonomous mode: auto-record all discovered sensors to SD card without waiting for MQTT control")
    parser.add_argument("--raw-dir", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sdcard_data"), help="Base directory for raw .bin/.json and spectrum CSV files (default: project sdcard_data)")
    parser.add_argument("--throughput-test", action="store_true", default=False, help="Run 60s BLE throughput & packet-loss measurement")

    args = parser.parse_args()

    import uuid
    random_suffix = uuid.uuid4().hex[:6]
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{args.gateway_id}-{args.asset or 'gw'}-{random_suffix}")

    def on_control_message(c, userdata, msg):
        """Handle incoming command messages from backend dashboard to configure sampling rate, duty cycle, etc."""
        try:
            topic_parts = msg.topic.split('/')
            asset_id = topic_parts[1] if len(topic_parts) >= 3 else ""
            ctrl = json.loads(msg.payload.decode('utf-8'))
            print(f"📥 [Gateway Control] Received configuration for '{asset_id}': {ctrl}")

            # Track per-node active streaming state, sampling rate & duty cycle at the gateway level
            global _active_streaming_nodes, _configured_sampling_rates, _configured_duty_cycles, _duty_cycle_start
            if "sampling_rate" in ctrl or "rate" in ctrl:
                target_rate = int(ctrl.get("sampling_rate") or ctrl.get("rate") or 12800)
                _configured_sampling_rates[asset_id] = target_rate
                print(f"⚙️ [Gateway Config] Sensor node '{asset_id}' sampling rate updated to {target_rate} Hz.")
            if "duty_cycle" in ctrl or "schedule" in ctrl:
                dc = str(ctrl.get("duty_cycle") or ctrl.get("schedule") or "every_30s")
                _configured_duty_cycles[asset_id] = dc
                _duty_cycle_start[asset_id] = None
                print(f"⏱️ [Gateway Config] Sensor node '{asset_id}' duty cycle updated to '{dc}'.")
            if "streaming" in ctrl:
                if ctrl["streaming"]:
                    _active_streaming_nodes.add(asset_id)
                    _duty_cycle_start[asset_id] = None
                    print(f"🟢 [Gateway Streaming] Sensor node '{asset_id}' streaming ACTIVE.")
                else:
                    _active_streaming_nodes.discard(asset_id)
                    print(f"🔴 [Gateway Streaming] Sensor node '{asset_id}' streaming PAUSED.")

            # Send over active USB Serial if matching or generic
            global _active_serial_conn
            if _active_serial_conn and _active_serial_conn.is_open:
                cmd_line = (json.dumps(ctrl) + "\n").encode('utf-8')
                _active_serial_conn.write(cmd_line)
                _active_serial_conn.flush()
                print(f"📡 [USB Control] Forwarded command to Seeed Studio XIAO over USB Serial.")

            # Send over active BLE client: targeted to specific device if mapped, or broadcast to all if unmapped
            global _active_ble_clients, _asset_to_ble_address, _gateway_event_loop
            target_ble_addr = _asset_to_ble_address.get(asset_id)
            for dev_addr, (b_client, b_rx_char) in list(_active_ble_clients.items()):
                if target_ble_addr and dev_addr != target_ble_addr:
                    continue
                if b_client and b_client.is_connected and b_rx_char:
                    cmd_bytes = (json.dumps(ctrl) + "\n").encode('utf-8')
                    if _gateway_event_loop and not _gateway_event_loop.is_closed():
                        asyncio.run_coroutine_threadsafe(b_client.write_gatt_char(b_rx_char, cmd_bytes, response=False), _gateway_event_loop)
                    print(f"📡 [BLE Control] Forwarded command to wireless sensor node {dev_addr} for '{asset_id}'.")
        except Exception as ex:
            print(f"⚠️ [Gateway Control Error] Failed to route control message: {ex}")

    def on_connect(c, userdata, flags, rc, properties=None):
        if rc == 0:
            print(f"✅ Connected to MQTT Broker at {args.host}:{args.port}")
            c.subscribe("sensors/+/control")
            print("Subscribed to control topic: sensors/+/control")
        else:
            print(f"❌ Failed to connect to MQTT broker, return code: {rc}")

    client.on_connect = on_connect
    client.on_message = on_control_message

    print(f"🔌 Connecting to MQTT Broker at {args.host}:{args.port}...")
    mqtt_connected = False
    max_attempts = 2 if getattr(args, 'auto_record', False) else 4
    for attempt in range(max_attempts):
        try:
            client.connect(args.host, args.port, keepalive=60)
            client.loop_start()
            mqtt_connected = True
            break
        except Exception as e:
            print(f"⚠️ MQTT broker unavailable at {args.host}:{args.port} (attempt {attempt+1}/{max_attempts}): {e}")
            time.sleep(1)

    if not mqtt_connected:
        print("🌐 [Offline Field Mode] Running autonomously without MQTT broker. BLE acquisition & SD card/Samba logging ACTIVE.")

    # Dispatch to Auto Dual Mode (Concurrent Serial + BLE)
    if args.mode == "auto":
        try:
            asyncio.run(run_auto_mode(client, args))
        except KeyboardInterrupt:
            print("\n🛑 Gateway stopped by user.")
        finally:
            client.loop_stop()
            client.disconnect()
        return

    # Dispatch to Bluetooth Low Energy async mode
    if args.mode == "ble":
        print(f"🚀 Gateway started [BLE WIRELESS mode]")
        try:
            asyncio.run(run_ble_mode(client, args))
        except KeyboardInterrupt:
            print("\n🛑 Gateway stopped by user.")
        finally:
            client.loop_stop()
            client.disconnect()
        return

    # Standard Serial USB or Simulation mode
    try:
        reader = SensorReader(mode=args.mode, asset_id=args.asset, port=args.serial_port, baud=args.baud)
    except ConnectionError:
        print("\n🔄 Falling back to simulation mode so testing can continue uninterrupted...")
        reader = SensorReader(mode="simulation", asset_id=args.asset)
        args.mode = "simulation"

    print(f"🚀 Gateway started [{args.mode.upper()} mode]")
    print(f"📡 Dynamic MQTT Telemetry publishing at {1.0 / args.interval:.1f} Hz")
    print("Press Ctrl+C to stop.\n")

    try:
        while True:
            readings = reader.read_telemetry()
            current_asset_id = readings.pop("_asset_id", args.asset)
            current_asset_name = readings.pop("_asset_name", current_asset_id.replace('-', ' ').title())

            topic = f"sensors/{current_asset_id}/telemetry"
            payload = {
                "asset_id": current_asset_id,
                "asset_name": current_asset_name,
                "name": current_asset_name,
                "gateway_id": args.gateway_id,
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "sensors": readings,
                "quality": 100
            }

            msg_str = json.dumps(payload)
            client.publish(topic, msg_str, qos=0)
            print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] [{current_asset_id} ({current_asset_name})] VelX: {readings['vibration_x']:.4f} m/s | AccelX: {readings.get('accel_x', 0.0):.2f} m/s² | Temp: {readings['temperature']:.1f} °C | RPM: {readings['rpm']:.0f} | Battery: {readings.get('battery_pct', 100)}% (12.8 kHz)")

            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n🛑 Gateway stopped by user.")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
