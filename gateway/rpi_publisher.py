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
import paho.mqtt.client as mqtt

NUS_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_TX_CHAR_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
NUS_RX_CHAR_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"

# Per-sensor active control & SD storage settings
# Strict Admin Control: Nodes do NOT stream packets until admin explicitly starts them in Test Design
_active_streaming_nodes = set()
_configured_sampling_rates = {}
_latest_spectrum = {}
_raw_burst_buffers = {}
_last_raw_live_pub = {}
_last_raw_fft_ts = {}
_raw_dc_baseline = {}
_last_node_env = {}
_last_fw_json_ts = {}
_last_ctrl_sync_ts = {}
_temp_session_buffers = {}


def _flush_pt100_temperature(asset_id: str, force: bool = False, close_session: bool = False):
    """Persist genuine 2 Hz PT100 temperature probe time-series into dedicated sdcard_data/<asset_id>/temperature/ NumPy folder."""
    buf = _temp_session_buffers.get(asset_id)
    if not buf or not buf["rows"]:
        if close_session:
            _temp_session_buffers.pop(asset_id, None)
        return
    now_t = time.time()
    if not force and len(buf["rows"]) > 1 and (now_t - buf["last_flush"]) < 2.0:
        return
    import numpy as np
    os.makedirs(buf["dir"], exist_ok=True)
    arr = np.array(buf["rows"], dtype="<f8")  # shape (M, 3): [unix_timestamp_s, elapsed_sec, temp_celsius]
    tmp_path = os.path.join(buf["dir"], f".tmp_{os.getpid()}_{buf['stem']}.npy")
    np.save(tmp_path, arr)
    os.replace(tmp_path, buf["npy_path"])
    buf["last_flush"] = now_t
    temps = arr[:, 2]
    meta = {
        "asset_id": asset_id,
        "file": buf["stem"] + ".npy",
        "format": "numpy .npy, dtype float64 little-endian, shape (M, 3), columns [unix_timestamp_s, elapsed_sec, temp_celsius]",
        "sensor": "PT100 3-wire RTD via ADS1220 24-bit ADC (IEC 60751 Callendar-Van Dusen)",
        "sampling_rate_hz": 2.0,
        "sample_count": int(arr.shape[0]),
        "duration_sec": round(float(arr[-1, 1]), 2),
        "min_temp_c": round(float(temps.min()), 2),
        "max_temp_c": round(float(temps.max()), 2),
        "mean_temp_c": round(float(temps.mean()), 2),
        "latest_temp_c": round(float(temps[-1]), 2),
        "start_local": buf["start_local"],
        "last_update_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    with open(buf["json_path"], "w", encoding="utf-8") as jf:
        json.dump(meta, jf, indent=2)
    if close_session:
        print(f"🌡️ [PT100 SAVED] Closed {asset_id} temperature session ({arr.shape[0]} samples, {meta['min_temp_c']}–{meta['max_temp_c']} °C) -> {buf['npy_path']}")
        _temp_session_buffers.pop(asset_id, None)


def _record_pt100_temperature(asset_id: str, temp_c: float, raw_dir: str):
    """Record a genuine hardware PT100 probe measurement into the dedicated temperature NumPy folder."""
    if not math.isfinite(temp_c) or temp_c <= -100.0 or temp_c >= 500.0:
        return
    now_t = time.time()
    buf = _temp_session_buffers.get(asset_id)
    if buf is not None and buf["rows"]:
        # Drop duplicate packet if delivered over both USB and BLE within 150 ms
        if (now_t - buf["rows"][-1][0]) < 0.15:
            return
    if buf is None:
        now_local = datetime.datetime.now()
        temp_dir = os.path.join(raw_dir, asset_id, "temperature")
        os.makedirs(temp_dir, exist_ok=True)
        stem = f"temp_{now_local.strftime('%Y%m%d_%H%M%S')}_2Hz"
        buf = {
            "t0": now_t,
            "last_flush": 0.0,
            "dir": temp_dir,
            "stem": stem,
            "npy_path": os.path.join(temp_dir, stem + ".npy"),
            "json_path": os.path.join(temp_dir, stem + ".json"),
            "start_local": now_local.isoformat(),
            "rows": [],
        }
        _temp_session_buffers[asset_id] = buf
        print(f"🌡️ [PT100 LOGGING] Recording real PT100 probe data to {buf['npy_path']}")
    elapsed = round(now_t - buf["t0"], 3)
    buf["rows"].append((now_t, elapsed, round(float(temp_c), 3)))
    _flush_pt100_temperature(asset_id, force=(len(buf["rows"]) == 1))


import atexit
atexit.register(lambda: [_flush_pt100_temperature(a, force=True, close_session=True) for a in list(_temp_session_buffers.keys())])


def _finalize_raw_burst(asset_id, burst_id, entry, raw_dir):
    import numpy as np
    _flush_pt100_temperature(asset_id, force=True, close_session=False)
    total_seqs = entry["total"]
    rate_hz = entry["rate"]
    scale_lsb = entry["scale"]
    dropped = entry["dropped"]
    scale_ms2 = 9.80665 / float(scale_lsb or 2000)
    raw = b"".join(entry["frames"][i] for i in sorted(entry["frames"]))
    usable = (len(raw) // 6) * 6
    if usable == 0:
        return
    arr = np.frombuffer(raw[:usable], dtype="<i2").reshape(-1, 3)
    now_local = datetime.datetime.now()
    out_dir = os.path.join(raw_dir, asset_id, "acceleration")
    os.makedirs(out_dir, exist_ok=True)
    stem = f"burst_{now_local.strftime('%Y%m%d_%H%M%S')}_{rate_hz}Hz"
    npy_path = os.path.join(out_dir, stem + ".npy")
    tmp_path = os.path.join(out_dir, f".tmp_{os.getpid()}_{stem}.npy")
    np.save(tmp_path, arr)
    os.replace(tmp_path, npy_path)
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    elapsed_s = round(time.time() - entry.get("t0", time.time()), 2)
    latest_temp = _last_node_env.get(asset_id, {}).get("temperature")
    meta = {
        "asset_id": asset_id,
        "file": stem + ".npy",
        "format": "numpy .npy, dtype int16 little-endian, shape (N, 3), columns X,Y,Z in raw counts",
        "rate_hz": int(rate_hz),
        "scale_ms2_per_lsb": scale_ms2,
        "sample_count": int(arr.shape[0]),
        "frames_expected": int(total_seqs),
        "frames_received": int(len(entry["frames"])),
        "dropped_count": int(dropped),
        "collection_and_transfer_sec": elapsed_s,
        "pt100_temp_c_latest": round(float(latest_temp), 2) if latest_temp is not None else None,
        "temperature_folder": f"{asset_id}/temperature/",
        "start_utc": now_utc.isoformat(),
        "burst_id": int(burst_id),
    }
    with open(os.path.join(out_dir, stem + ".json"), "w", encoding="utf-8") as jf:
        json.dump(meta, jf, indent=2)
    print(f"💾 [RAW BURST] Saved {asset_id} burst={burst_id} ({arr.shape[0]} samples @ {rate_hz} Hz, {len(entry['frames'])}/{total_seqs} frames in {elapsed_s}s) to {npy_path}")

def _process_raw_frame(asset_id, frame_bytes, raw_dir, mqtt_client=None, gateway_id="rpi5-iaa-node-01", asset_name="", auto_record=False):
    if not auto_record and asset_id not in _active_streaming_nodes:
        for k in [k for k in _raw_burst_buffers if k[0] == asset_id]:
            del _raw_burst_buffers[k]
        return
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
    # Finalize any older incomplete burst for this asset if a new burst_id started
    for old_key in [k for k in list(_raw_burst_buffers.keys()) if k[0] == asset_id and k[1] != burst_id]:
        old_entry = _raw_burst_buffers.pop(old_key)
        if old_entry["frames"]:
            _finalize_raw_burst(asset_id, old_key[1], old_entry, raw_dir)

    key = (asset_id, burst_id)
    now_t = time.time()
    entry = _raw_burst_buffers.setdefault(key, {"total": total_seqs, "rate": rate_hz, "scale": scale_lsb, "dropped": dropped, "t0": now_t, "last_rx": now_t, "frames": {}})
    entry["last_rx"] = now_t
    payload_raw = bytes(frame_bytes[20:20 + pay_len])
    entry["frames"][seq] = payload_raw

    n_recv = len(entry["frames"])
    if n_recv == 1 or n_recv % 250 == 0:
        print(f"📊 [RAW BURST RX] {asset_id} burst={burst_id}: {n_recv}/{total_seqs} frames @ {rate_hz} Hz")

    # Keep 1 Hz real FFT spectrum updated from genuine incoming raw ADXL382 samples during burst transfers
    if n_recv >= 32 and (now_t - _last_raw_fft_ts.get(asset_id, 0.0)) >= 1.0:
        _last_raw_fft_ts[asset_id] = now_t
        try:
            import numpy as np
            recent_keys = sorted(entry["frames"])[-32:]
            raw_1k = b"".join(entry["frames"][k] for k in recent_keys)
            u1k = (len(raw_1k) // 6) * 6
            if u1k >= 1024 * 6:
                blk = np.frombuffer(raw_1k[u1k - 1024 * 6:u1k], dtype="<i2").reshape(1024, 3).astype(np.float64)
                sc = 9.80665 / float(scale_lsb or 2000)
                ac = (blk - blk.mean(axis=0)) * sc
                rms_axes = np.sqrt(np.mean(ac ** 2, axis=0))
                ax_idx = int(np.argmax(rms_axes))
                sig = ac[:, ax_idx]
                win = np.hanning(1024)
                mag = np.abs(np.fft.rfft(sig * win)) * (2.0 / np.sum(win))
                grp = mag[1:513].reshape(64, 8).max(axis=1)
                db = 20.0 * np.log10(np.maximum(grp, 1e-6) / 10.0)
                bins_u8 = np.clip(np.round((db - (-60.0)) * (255.0 / 60.0)), 0, 255).astype(int).tolist()
                _latest_spectrum[asset_id] = {
                    "meas_hz": int(rate_hz),
                    "win_us": int(round(1024.0 * 1e6 / float(rate_hz or 8000))),
                    "fft_us": 0,
                    "invalid_win": 0,
                    "axis": ("X", "Y", "Z")[ax_idx],
                    "db_floor": -60,
                    "db_ref": 10.0,
                    "rms": round(float(rms_axes[ax_idx]), 4),
                    "peak": round(float(grp.max()), 4),
                    "bins": bins_u8,
                }
        except Exception:
            pass

    # Fallback live MQTT publish ONLY if firmware hasn't sent a direct 2 Hz PT100 JSON packet in >1.5s
    if mqtt_client and (now_t - _last_fw_json_ts.get(asset_id, 0.0)) > 1.5 and (now_t - _last_raw_live_pub.get(asset_id, 0.0)) >= 0.5 and len(payload_raw) >= 6:
        _last_raw_live_pub[asset_id] = now_t
        try:
            import numpy as np
            usable_c = (len(payload_raw) // 6) * 6
            chunk_arr = np.frombuffer(payload_raw[:usable_c], dtype="<i2").reshape(-1, 3).astype(np.float64)
            scale_ms2 = 9.80665 / float(scale_lsb or 2000)
            chunk_ms2 = chunk_arr * scale_ms2
            mean_xyz = chunk_ms2.mean(axis=0)
            base = _raw_dc_baseline.get(asset_id)
            if base is None:
                base = mean_xyz
            else:
                base = 0.9 * base + 0.1 * mean_xyz
            _raw_dc_baseline[asset_id] = base
            dyn = chunk_ms2 - base
            ax_val = float(np.sqrt(np.mean(dyn[:, 0] ** 2)))
            ay_val = float(np.sqrt(np.mean(dyn[:, 1] ** 2)))
            az_val = float(np.sqrt(np.mean(dyn[:, 2] ** 2)))
            dt_chunk = float(chunk_arr.shape[0]) / float(rate_hz or 8000)
            vx_val = float(np.sqrt(np.mean((np.cumsum(dyn[:, 0]) / float(rate_hz or 8000)) ** 2))) if dt_chunk > 0 else 0.0
            vy_val = float(np.sqrt(np.mean((np.cumsum(dyn[:, 1]) / float(rate_hz or 8000)) ** 2))) if dt_chunk > 0 else 0.0
            kin = process_sensor_kinematics(asset_id, vx_val, vy_val, ax_val, ay_val, sample_rate_hz=int(rate_hz))
            env = _last_node_env.get(asset_id, {})
            disp_name = asset_name or env.get("name") or f"Sensor Node ({asset_id.split('-')[-1].upper()})"
            readings = {
                "vibration_x": kin["vibration_x"],
                "vibration_y": kin["vibration_y"],
                "accel_x": kin["accel_x"],
                "accel_y": kin["accel_y"],
                "accel_z": round(az_val, 4),
                "accel_g": kin["accel_g"],
                "temperature": float(env.get("temperature", 21.0)),
                "rpm": float(env.get("rpm", 0.0)),
                "battery_pct": int(env.get("battery_pct", 100)),
                "sample_rate_hz": int(rate_hz),
                "burst_state": "active",
            }
            if asset_id in _latest_spectrum:
                readings["spectrum"] = _latest_spectrum[asset_id]
            live_msg = {
                "asset_id": asset_id,
                "asset_name": disp_name,
                "name": disp_name,
                "gateway_id": gateway_id,
                "transport": "ble",
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "sensors": readings,
                "quality": 100,
            }
            if getattr(mqtt_client, "is_connected", lambda: False)():
                mqtt_client.publish(f"sensors/{asset_id}/telemetry", json.dumps(live_msg), qos=0)
        except Exception:
            pass

    if n_recv == total_seqs or (seq == total_seqs - 1 and n_recv >= int(total_seqs * 0.98)):
        del _raw_burst_buffers[key]
        _finalize_raw_burst(asset_id, burst_id, entry, raw_dir)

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
_last_standby_announce_time = {}
_asset_to_ble_address = {}
_active_serial_conn = None
_active_ble_clients = {}
_gateway_event_loop = None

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

def process_sensor_kinematics(asset_id, raw_vx, raw_vy, explicit_ax=None, explicit_ay=None, sample_rate_hz=8000):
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


def _dispatch_fw_command(asset_id: str, fw_cmd: dict):
    """Send compact (<64 B) JSON command to target node over USB Serial and/or BLE NUS RX."""
    global _active_serial_conn, _active_ble_clients, _asset_to_ble_address, _gateway_event_loop, _last_ctrl_sync_ts
    _last_ctrl_sync_ts[asset_id] = time.time()
    cmd_bytes = (json.dumps(fw_cmd, separators=(",", ":")) + "\n").encode("utf-8")

    if _active_serial_conn and _active_serial_conn.is_open:
        try:
            _active_serial_conn.write(cmd_bytes)
            _active_serial_conn.flush()
            print(f"📡 [USB Control] Sent {fw_cmd} to XIAO over USB Serial.")
        except Exception:
            _active_serial_conn = None

    target_ble_addr = _asset_to_ble_address.get(asset_id)
    for dev_addr, (b_client, b_rx_char) in list(_active_ble_clients.items()):
        if target_ble_addr and dev_addr != target_ble_addr:
            continue
        if b_client and b_client.is_connected and b_rx_char:
            if _gateway_event_loop and not _gateway_event_loop.is_closed():
                props = set(getattr(b_rx_char, "properties", []) or [])
                use_resp = "write-without-response" not in props
                async def _send_chunked(client=b_client, char=b_rx_char, data=cmd_bytes, resp=use_resp, addr=dev_addr):
                    try:
                        for i in range(0, len(data), 20):
                            await client.write_gatt_char(char, data[i:i+20], response=resp)
                            await asyncio.sleep(0.015)
                    except Exception as ex:
                        print(f"⚠️ [BLE Write Error] {addr}: {ex}")
                asyncio.run_coroutine_threadsafe(_send_chunked(), _gateway_event_loop)
                print(f"📡 [BLE Control] Sent {fw_cmd} to {dev_addr} for '{asset_id}'.")


async def run_ble_mode(mqtt_client, args):
    """
    Asynchronous Bluetooth Low Energy (BLE) ingestion loop.
    Scans for nearby Seeed Studio XIAO sensor nodes advertising Nordic UART Service (NUS),
    connects wirelessly, and publishes live telemetry packets to Mosquitto MQTT.
    """
    from bleak import BleakScanner, BleakClient
    global _gateway_event_loop
    _gateway_event_loop = asyncio.get_running_loop()

    print("📡 [BLE Gateway] Starting Bluetooth LE multi-node wireless receiver...")
    print(f"Targeting devices advertising 'IAA-*' or Nordic UART Service ({NUS_SERVICE_UUID})")

    connected_addresses = set()
    connecting_addresses = set()

    async def handle_device_connection(device):
        address = device.address
        name = device.name or "IAA-Sensor"
        connected_addresses.add(address)
        connecting_addresses.add(address)
        line_buffer = ""

        raw_buf = bytearray()
        ble_asset = f"xiao-{name.split('-')[-1].lower()}" if "-" in name else str(args.asset)
        if ble_asset and address:
            _asset_to_ble_address[ble_asset] = address

        def handle_rx(_: int, data: bytearray):
            nonlocal line_buffer, ble_asset
            raw_buf.extend(data)
            while True:
                idx = raw_buf.find(b"\xAA\x55IA")
                if idx == -1:
                    break
                if idx > 0:
                    line_buffer += bytes(raw_buf[:idx]).decode("utf-8", errors="replace")
                    del raw_buf[:idx]
                if len(raw_buf) < 6:
                    break
                # Validate frame header (type=1, payload multiple of 6 up to 192 B); skip false magic match if invalid
                if raw_buf[4] != 1 or raw_buf[5] == 0 or raw_buf[5] > 192 or (raw_buf[5] % 6) != 0:
                    line_buffer += bytes(raw_buf[:4]).decode("utf-8", errors="replace")
                    del raw_buf[:4]
                    continue
                if len(raw_buf) < 24:
                    break
                frame_len = 24 + raw_buf[5]
                if len(raw_buf) < frame_len:
                    break
                frame = bytes(raw_buf[:frame_len])
                del raw_buf[:frame_len]
                _process_raw_frame(
                    ble_asset,
                    frame,
                    args.raw_dir,
                    mqtt_client=mqtt_client,
                    gateway_id=args.gateway_id,
                    asset_name=_last_node_env.get(ble_asset, {}).get("name", ""),
                    auto_record=getattr(args, "auto_record", False),
                )
            if raw_buf and not raw_buf.startswith(b"\xAA\x55IA"):
                # Keep trailing 1-3 bytes if they could be the start of 0xAA 0x55 I A
                tail = 0
                for k in (3, 2, 1):
                    if len(raw_buf) >= k and bytes(raw_buf[-k:]) == b"\xAA\x55IA"[:k]:
                        tail = k
                        break
                flush_len = len(raw_buf) - tail
                if flush_len > 0:
                    line_buffer += bytes(raw_buf[:flush_len]).decode("utf-8", errors="replace")
                    del raw_buf[:flush_len]
            while "\n" in line_buffer:
                line, line_buffer = line_buffer.split("\n", 1)
                line = line.strip()
                if not line:
                    continue
                if line.startswith("{") and line.endswith("}"):
                    try:
                        payload_json = json.loads(line)
                        # Flush any stale/completed burst buffer ONLY if no raw frames arrived in the last 6.0s
                        now_j = time.time()
                        for pend_k in [k for k in list(_raw_burst_buffers.keys()) if k[0] == ble_asset]:
                            if (now_j - _raw_burst_buffers[pend_k].get("last_rx", now_j)) > 6.0:
                                pend_e = _raw_burst_buffers.pop(pend_k)
                                if pend_e["frames"]:
                                    _finalize_raw_burst(ble_asset, pend_k[1], pend_e, args.raw_dir)

                        if "meas_hz" in payload_json and "bins" in payload_json:
                            ble_asset = f"xiao-{name.split('-')[-1].lower()}" if "-" in name else str(args.asset)
                            _handle_spectrum_packet(ble_asset, payload_json, args.raw_dir)
                            continue
                        if payload_json.get("burst_state") == "sleep":
                            print(f"💤 [BLE] {name} entering low-power sleep for duty cycle.")
                            continue

                        asset_id = str(payload_json.get("asset_id") or payload_json.get("id") or ble_asset or args.asset).strip()
                        if asset_id:
                            ble_asset = asset_id
                        default_friendly = f"Sensor Node ({asset_id.split('-')[-1].upper()})" if "-" in asset_id else asset_id.title()
                        asset_name = str(payload_json.get("name") or payload_json.get("asset_name") or _last_node_env.get(asset_id, {}).get("name") or default_friendly).strip()

                        # Map asset_id to hardware Bluetooth device address for targeted control routing
                        global _asset_to_ble_address
                        if asset_id and address:
                            _asset_to_ble_address[asset_id] = address

                        global _active_streaming_nodes, _last_standby_announce_time
                        is_active_target = getattr(args, "auto_record", False) or (asset_id in _active_streaming_nodes)

                        # Handle standby heartbeat packet
                        if payload_json.get("burst_state") == "standby":
                            if is_active_target:
                                if (time.time() - _last_ctrl_sync_ts.get(asset_id, 0.0)) >= 2.0:
                                    target_r = int(_configured_sampling_rates.get(asset_id, 8000))
                                    _dispatch_fw_command(asset_id, {"rate": target_r, "schedule": "continuous", "streaming": True})
                                continue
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
                                    "sensors": {"burst_state": "standby", "sample_rate_hz": int(_configured_sampling_rates.get(asset_id) or payload_json.get("rate") or 8000)},
                                    "quality": 100
                                }
                                mqtt_client.publish(f"sensors/{asset_id}/telemetry", json.dumps(standby_msg), qos=0)
                                print(f"📡 [BLE Discovery] Announced '{asset_id}' ({asset_name}) to dashboard in standby.")
                            continue

                        # Strict Admin Control: Only stream if explicitly activated in Test Design (unless --auto-record is active)
                        if not is_active_target:
                            if (time.time() - _last_ctrl_sync_ts.get(asset_id, 0.0)) >= 2.0:
                                _dispatch_fw_command(asset_id, {"streaming": False})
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
                                    "sensors": {"burst_state": "standby", "sample_rate_hz": int(_configured_sampling_rates.get(asset_id) or payload_json.get("rate") or 8000)},
                                    "quality": 100
                                }
                                mqtt_client.publish(f"sensors/{asset_id}/telemetry", json.dumps(standby_msg), qos=0)
                                print(f"📡 [BLE Discovery] Announced '{asset_id}' ({asset_name}) to dashboard in standby.")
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
                        packet_rate = int(configured_rate or payload_json.get("rate") or payload_json.get("sampling_rate") or 8000)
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
                        _last_fw_json_ts[asset_id] = time.time()
                        _last_node_env[asset_id] = {
                            "temperature": readings["temperature"],
                            "rpm": readings["rpm"],
                            "battery_pct": readings["battery_pct"],
                            "name": asset_name,
                        }
                        if any(k in payload_json for k in ("temperature", "temp", "t")):
                            _record_pt100_temperature(asset_id, readings["temperature"], args.raw_dir)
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
                        print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] [BLE-WIRELESS] [{asset_id} ({asset_name})] VelX: {readings['vibration_x']:.4f} m/s | AccelX: {readings['accel_x']:.2f} m/s² | Temp: {readings['temperature']:.1f} °C | RPM: {readings['rpm']:.0f} | Battery: {readings['battery_pct']}% ({readings['sample_rate_hz']} Hz)")
                    except Exception as err:
                        print(f"[BLE-WARN] Incomplete JSON packet ({err}): {line}")
                else:
                    print(f"[BLE LOG] {line}")

        try:
            print(f"🔗 [BLE] Connecting wirelessly to {name} ({address})...")
            last_conn_err = None
            for attempt in range(5):
                try:
                    async with BleakClient(device, timeout=15.0, services=[NUS_SERVICE_UUID]) as client:
                        last_conn_err = None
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
                        connecting_addresses.discard(address)
                        print(f"📥 [BLE] Subscribed to {name} Nordic UART stream. Ready.")

                        if getattr(args, "auto_record", False) or (ble_asset in _active_streaming_nodes):
                            await asyncio.sleep(0.2)
                            target_r = int(_configured_sampling_rates.get(ble_asset, 8000))
                            _dispatch_fw_command(ble_asset, {"rate": target_r, "schedule": "continuous", "streaming": True})
                        elif mqtt_client and mqtt_client.is_connected():
                            default_friendly = f"Sensor Node ({ble_asset.split('-')[-1].upper()})" if "-" in ble_asset else ble_asset.title()
                            standby_msg = {
                                "asset_id": ble_asset,
                                "asset_name": default_friendly,
                                "name": default_friendly,
                                "gateway_id": args.gateway_id,
                                "transport": "ble",
                                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                "sensors": {"burst_state": "standby", "sample_rate_hz": int(_configured_sampling_rates.get(ble_asset, 8000))},
                                "quality": 100
                            }
                            mqtt_client.publish(f"sensors/{ble_asset}/telemetry", json.dumps(standby_msg), qos=0)
                            print(f"📡 [BLE Discovery] Announced '{ble_asset}' ({default_friendly}) to dashboard in standby.")

                        while client.is_connected:
                            await asyncio.sleep(1)

                    print(f"⚠️ [BLE] Disconnected from wireless node {name}.")
                    break
                except Exception as conn_ex:
                    last_conn_err = conn_ex
                    await asyncio.sleep(0.35)
            if last_conn_err is not None:
                raise last_conn_err
        except Exception as e:
            print(f"[BLE-ERR] Connection error on {name}: {e}")
            await asyncio.sleep(1.5)
        finally:
            connecting_addresses.discard(address)
            connected_addresses.discard(address)
            _active_ble_clients.pop(address, None)

    tasks = set()
    while True:
        try:
            # Clean up finished tasks
            tasks = {t for t in tasks if not t.done()}

            # Pause active BLE scanning while a connection GATT handshake is in progress (prevents macOS CoreBluetooth disconnect)
            if connecting_addresses:
                await asyncio.sleep(0.5)
                continue

            # Scan for advertising sensor nodes not yet connected
            devices = await BleakScanner.discover(timeout=3.5, return_adv=True)
            for d, adv in devices.values():
                name = d.name or adv.local_name or ""
                uuids = [u.lower() for u in (adv.service_uuids or [])]
                if (name.startswith("IAA-") or NUS_SERVICE_UUID in uuids) and d.address not in connected_addresses:
                    print(f"🎯 [BLE] Discovered new wireless sensor: '{name}' ({d.address}) RSSI: {adv.rssi} dBm")
                    task = asyncio.create_task(handle_device_connection(d))
                    tasks.add(task)
                    break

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
                        if "log" in data and "id" not in data and "asset_id" not in data:
                            print(f"[XIAO LOG] {data['log']}")
                            continue
                        if data.get("burst_state") == "sleep":
                            continue

                        asset_id = str(data.get("asset_id") or data.get("id") or args.asset).strip()
                        if not asset_id:
                            continue
                        asset_name = str(data.get("name") or data.get("asset_name") or asset_id.replace('-', ' ').title()).strip()

                        # Strict Admin Control: Only stream if explicitly activated in Test Design (unless --auto-record is active)
                        global _active_streaming_nodes, _last_standby_announce_time
                        if not getattr(args, 'auto_record', False) and asset_id not in _active_streaming_nodes:
                            now_ts = time.time()
                            if (now_ts - _last_standby_announce_time.get(asset_id, 0.0)) >= 5.0 and mqtt_client and mqtt_client.is_connected():
                                _last_standby_announce_time[asset_id] = now_ts
                                standby_msg = {
                                    "asset_id": asset_id,
                                    "asset_name": asset_name,
                                    "name": asset_name,
                                    "gateway_id": args.gateway_id,
                                    "transport": "usb_serial",
                                    "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                    "sensors": {"burst_state": "standby", "sample_rate_hz": int(data.get("rate") or data.get("sampling_rate") or 8000)},
                                    "quality": 100
                                }
                                mqtt_client.publish(f"sensors/{asset_id}/telemetry", json.dumps(standby_msg), qos=0)
                                print(f"📡 [USB Discovery] Announced '{asset_id}' ({asset_name}) to dashboard in standby.")
                            continue
                        raw_vx = float(data.get("vibration_x") if data.get("vibration_x") is not None else data.get("vx", data.get("vib_x", 0.0)))
                        raw_vy = float(data.get("vibration_y") if data.get("vibration_y") is not None else data.get("vy", data.get("vib_y", 0.0)))
                        explicit_ax = data.get("accel_x") or data.get("ax")
                        explicit_ay = data.get("accel_y") or data.get("ay")
                        configured_rate = _configured_sampling_rates.get(asset_id)
                        packet_rate = int(configured_rate or data.get("rate") or data.get("sampling_rate") or 8000)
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
                        if any(k in data for k in ("temperature", "temp", "t")):
                            _record_pt100_temperature(asset_id, readings["temperature"], args.raw_dir)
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
                        print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] [USB-SERIAL] [{asset_id} ({asset_name})] VelX: {readings['vibration_x']:.4f} m/s | AccelX: {readings['accel_x']:.2f} m/s² | Temp: {readings['temperature']:.1f} °C | RPM: {readings['rpm']:.0f} | Battery: {readings['battery_pct']}% ({readings['sample_rate_hz']} Hz)")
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
            fw_cmd = {}
            if "sampling_rate" in ctrl or "rate" in ctrl:
                target_rate = int(ctrl.get("sampling_rate") or ctrl.get("rate") or 8000)
                _configured_sampling_rates[asset_id] = target_rate
                fw_cmd["rate"] = target_rate
                print(f"⚙️ [Gateway Config] Sensor node '{asset_id}' sampling rate updated to {target_rate} Hz.")
            if "duty_cycle" in ctrl or "schedule" in ctrl:
                dc = str(ctrl.get("duty_cycle") or ctrl.get("schedule") or "every_30s")
                _configured_duty_cycles[asset_id] = dc
                _duty_cycle_start[asset_id] = None
                print(f"⏱️ [Gateway Config] Sensor node '{asset_id}' duty cycle updated to '{dc}'.")
            if "streaming" in ctrl or "active" in ctrl:
                is_stream = bool(ctrl["streaming"] if "streaming" in ctrl else ctrl["active"])
                fw_cmd["streaming"] = is_stream
                if is_stream:
                    _active_streaming_nodes.add(asset_id)
                    _duty_cycle_start[asset_id] = None
                    fw_cmd["rate"] = int(_configured_sampling_rates.get(asset_id, 8000))
                    fw_cmd["schedule"] = "continuous"
                    print(f"🟢 [Gateway Streaming] Sensor node '{asset_id}' streaming ACTIVE.")
                else:
                    _active_streaming_nodes.discard(asset_id)
                    _flush_pt100_temperature(asset_id, force=True, close_session=True)
                    for k in [k for k in list(_raw_burst_buffers.keys()) if k[0] == asset_id]:
                        del _raw_burst_buffers[k]
                    print(f"🔴 [Gateway Streaming] Sensor node '{asset_id}' streaming PAUSED.")
            elif asset_id in _active_streaming_nodes and fw_cmd:
                fw_cmd["streaming"] = True
                fw_cmd["schedule"] = "continuous"

            if fw_cmd:
                _dispatch_fw_command(asset_id, fw_cmd)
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
            print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] [{current_asset_id} ({current_asset_name})] VelX: {readings['vibration_x']:.4f} m/s | AccelX: {readings.get('accel_x', 0.0):.2f} m/s² | Temp: {readings['temperature']:.1f} °C | RPM: {readings['rpm']:.0f} | Battery: {readings.get('battery_pct', 100)}% ({readings.get('sample_rate_hz', 8000)} Hz)")

            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n🛑 Gateway stopped by user.")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
