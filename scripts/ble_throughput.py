#!/usr/bin/env python3
"""
60-second BLE NUS throughput & packet-loss test for IAA-* XIAO nodes on macOS.
Scans for IAA-*, connects, prints client.mtu_size, sends THROUGHPUT_TEST\n,
parses 240-byte TPUT frames, and saves summary to ~/CM_Data/tput_<timestamp>.json.
"""
import asyncio
import json
import os
import struct
import time
from datetime import datetime
from bleak import BleakClient, BleakScanner

NUS_TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
NUS_RX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
FRAME_MAGIC = b"TPUT"
FRAME_SIZE = 240


async def run_test():
    print("Scanning for IAA-* BLE device...")
    devices = await BleakScanner.discover(timeout=8.0)
    target = next((d for d in devices if d.name and d.name.startswith("IAA-")), None)
    if not target:
        print("No IAA-* device found. Ensure XIAO is powered and Bluetooth permission is granted.")
        return

    print(f"Connecting to {target.name} ({target.address})...")
    async with BleakClient(target.address, timeout=10.0) as client:
        mtu = getattr(client, "mtu_size", None)
        print(f"Connected! Negotiated MTU: {mtu}")

        buf = bytearray()
        bytes_received = 0
        seqs = []
        out_of_order = 0
        last_seq = -1

        def on_notify(_sender, data: bytearray):
            nonlocal bytes_received, out_of_order, last_seq
            bytes_received += len(data)
            buf.extend(data)
            while len(buf) >= FRAME_SIZE:
                idx = buf.find(FRAME_MAGIC)
                if idx == -1:
                    if len(buf) > 3:
                        del buf[:-3]
                    break
                if idx > 0:
                    del buf[:idx]
                if len(buf) < FRAME_SIZE:
                    break
                frame = bytes(buf[:FRAME_SIZE])
                del buf[:FRAME_SIZE]
                seq = struct.unpack("<I", frame[4:8])[0]
                if seq <= last_seq:
                    out_of_order += 1
                else:
                    last_seq = seq
                seqs.append(seq)

        await client.start_notify(NUS_TX_UUID, on_notify)
        print("Sending THROUGHPUT_TEST\\n and measuring for 60 s...")
        t0 = time.monotonic()
        await client.write_gatt_char(NUS_RX_UUID, b"THROUGHPUT_TEST\n", response=False)
        await asyncio.sleep(60.0)
        elapsed = time.monotonic() - t0
        await client.stop_notify(NUS_TX_UUID)

    total_frames = len(seqs)
    if total_frames > 0:
        expected = (max(seqs) - min(seqs)) + 1
        missing = max(0, expected - len(set(seqs)))
        missing_pct = (missing / expected) * 100.0 if expected > 0 else 0.0
    else:
        expected = 0
        missing = 0
        missing_pct = 0.0

    kbps = (bytes_received / 1024.0) / elapsed
    summary = {
        "device": target.name,
        "address": target.address,
        "mtu_size": mtu,
        "elapsed_s": round(elapsed, 2),
        "bytes_received": bytes_received,
        "sustained_kbps": round(kbps, 2),
        "frames_received": total_frames,
        "missing_seq_count": missing,
        "missing_pct": round(missing_pct, 3),
        "out_of_order_count": out_of_order,
    }
    print(json.dumps(summary, indent=2))

    out_dir = os.path.expanduser("~/CM_Data")
    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = os.path.join(out_dir, f"tput_{ts}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(f"Saved summary to {out_path}")


if __name__ == "__main__":
    asyncio.run(run_test())
