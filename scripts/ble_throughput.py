#!/usr/bin/env python3
"""
60-second BLE NUS throughput & packet-loss test (N=3 repeats) for IAA-* XIAO nodes on macOS.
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
SIZES = [244, 200, 100, 20]


async def run_single_pass(run_idx: int, frame_size: int):
    global FRAME_SIZE
    FRAME_SIZE = frame_size
    print(f"\n=== Size {frame_size} B (Run {run_idx}/{len(SIZES)}): Scanning for IAA-* BLE device... ===")
    devices = await BleakScanner.discover(timeout=8.0)
    target = next((d for d in devices if d.name and d.name.startswith("IAA-")), None)
    if not target:
        print("No IAA-* device found. Ensure XIAO is powered and Bluetooth permission is granted.")
        return None

    print(f"Connecting to {target.name} ({target.address})...")
    async with BleakClient(target.address, timeout=10.0) as client:
        mtu_initial = getattr(client, "mtu_size", None)
        print(f"Connected! Initial MTU: {mtu_initial}")

        buf = bytearray()
        bytes_received = 0
        discarded_bytes = 0
        seqs = []
        out_of_order = 0
        last_seq = -1
        board_logs = []
        per_sec_bytes = [0] * 60
        t_start_rx = None

        def on_notify(_sender, data: bytearray):
            nonlocal bytes_received, discarded_bytes, out_of_order, last_seq
            bytes_received += len(data)
            if t_start_rx is not None:
                sec_idx = min(59, max(0, int(time.monotonic() - t_start_rx)))
                per_sec_bytes[sec_idx] += len(data)
            if b'{"log":' in data:
                try:
                    board_logs.append(data.decode("utf-8", errors="replace").strip())
                except Exception:
                    pass
            buf.extend(data)
            while len(buf) >= FRAME_SIZE:
                idx = buf.find(FRAME_MAGIC)
                if idx == -1:
                    if len(buf) > 3:
                        discarded_bytes += len(buf) - 3
                        del buf[:-3]
                    break
                if idx > 0:
                    discarded_bytes += idx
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
        await asyncio.sleep(3.0)
        mtu_after_3s = getattr(client, "mtu_size", None)
        print(f"MTU after 3s: {mtu_after_3s}")
        print(f"Sending THROUGHPUT_TEST {frame_size}\\n and measuring for 60 s...")
        t_start_rx = time.monotonic()
        t0 = t_start_rx
        await client.write_gatt_char(NUS_RX_UUID, f"THROUGHPUT_TEST {frame_size}\n".encode(), response=False)
        await asyncio.sleep(60.0)
        elapsed = time.monotonic() - t0
        await asyncio.sleep(1.0)
        try:
            if client.is_connected:
                await client.stop_notify(NUS_TX_UUID)
        except Exception:
            pass

    timeline = [round(b / 1024.0, 2) for b in per_sec_bytes]
    peak_kbps = max(timeline) if timeline else 0.0
    print("Per-second KB/s timeline:", timeline)
    print("Board logs:", board_logs)

    discarded_bytes += len(buf)
    total_frames = len(seqs)
    if total_frames > 0:
        expected = (max(seqs) - min(seqs)) + 1
        missing = max(0, expected - len(set(seqs)))
        missing_pct = (missing / expected) * 100.0 if expected > 0 else 0.0
    else:
        missing = 0
        missing_pct = 0.0

    kbps = (bytes_received / 1024.0) / elapsed
    summary = {
        "run": run_idx,
        "frame_size": frame_size,
        "device": target.name,
        "address": target.address,
        "mtu_initial": mtu_initial,
        "mtu_after_3s": mtu_after_3s,
        "elapsed_s": round(elapsed, 2),
        "bytes_received": bytes_received,
        "discarded_bytes": discarded_bytes,
        "sustained_kbps": round(kbps, 2),
        "peak_kbps": peak_kbps,
        "frames_received": total_frames,
        "missing_seq_count": missing,
        "missing_pct": round(missing_pct, 3),
        "out_of_order_count": out_of_order,
        "board_logs": board_logs,
        "timeline_kbps": timeline,
    }
    print(json.dumps(summary, indent=2))
    return summary


async def main():
    results = []
    for i, sz in enumerate(SIZES, start=1):
        res = await run_single_pass(i, sz)
        if res:
            results.append(res)
        if i < len(SIZES):
            await asyncio.sleep(2.0)

    out_dir = os.path.expanduser("~/CM_Data")
    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = os.path.join(out_dir, f"tput_{ts}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"\nSaved {len(results)} run summaries to {out_path}")


if __name__ == "__main__":
    asyncio.run(main())
