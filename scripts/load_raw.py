#!/usr/bin/env python3
"""
Load and inspect raw binary vibration waveform (.bin) recorded by gateway/raw_writer.py.
Verifies header & sample count, converts to m/s^2, removes DC mean,
and plots 1s time series + FFT (Nyquist = rate_hz / 2).
"""
import argparse
import os
import struct
import sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HEADER_FMT = "<4sHHIfdQI32s"
HEADER_SIZE = struct.calcsize(HEADER_FMT)
RAW_MAGIC = b"IAA1"


def load_raw_bin(bin_path: str):
    with open(bin_path, "rb") as f:
        hdr_bytes = f.read(HEADER_SIZE)
        if len(hdr_bytes) < HEADER_SIZE:
            raise ValueError(f"File too short for header: {bin_path}")
        magic, version, axes, rate_hz, scale, start_ts, sample_count, dropped_count, asset_raw = struct.unpack(
            HEADER_FMT, hdr_bytes
        )
        if magic != RAW_MAGIC:
            raise ValueError(f"Invalid magic {magic!r}, expected {RAW_MAGIC!r}")
        asset_id = asset_raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        payload = f.read()

    expected_bytes = sample_count * axes * 2
    if len(payload) != expected_bytes:
        print(f"WARNING: payload bytes ({len(payload)}) != header sample_count*axes*2 ({expected_bytes})")
    actual_samples = len(payload) // (axes * 2)
    data_i16 = np.frombuffer(payload[: actual_samples * axes * 2], dtype="<i2").reshape(-1, axes)
    accel_ms2 = data_i16.astype(np.float64) * float(scale)

    meta = {
        "asset_id": asset_id,
        "version": version,
        "axes": axes,
        "rate_hz": rate_hz,
        "scale_ms2_per_lsb": scale,
        "start_time_unix": start_ts,
        "sample_count": actual_samples,
        "dropped_count": dropped_count,
    }
    return meta, accel_ms2


def main():
    parser = argparse.ArgumentParser(description="Verify and plot raw .bin vibration file")
    parser.add_argument("bin_path", help="Path to .bin file")
    parser.add_argument("--out", default=None, help="Output PNG path")
    args = parser.parse_args()

    meta, accel = load_raw_bin(args.bin_path)
    rate = meta["rate_hz"]
    print(f"Asset: {meta['asset_id']} | Rate: {rate} Hz | Samples: {meta['sample_count']} | Dropped: {meta['dropped_count']}")

    # Remove DC mean per axis
    accel_ac = accel - np.mean(accel, axis=0, keepdims=True)

    # 1s slice
    n_1s = min(rate, len(accel_ac))
    t = np.arange(n_1s) / float(rate)

    # FFT on X-axis (or full first 1s/entire signal)
    n_fft = len(accel_ac)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(rate))
    fft_x = np.abs(np.fft.rfft(accel_ac[:, 0])) * (2.0 / n_fft)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 7))
    for i, name in enumerate(["X", "Y", "Z"][: meta["axes"]]):
        ax1.plot(t, accel_ac[:n_1s, i], label=f"Accel {name}", linewidth=0.7, alpha=0.85)
    ax1.set_title(f"{meta['asset_id']} — {rate} Hz (1s Time Series, DC Removed, Dropped={meta['dropped_count']})")
    ax1.set_xlabel("Time (s)")
    ax1.set_ylabel("Acceleration (m/s²)")
    ax1.legend(loc="upper right")
    ax1.grid(True, alpha=0.3)

    ax2.plot(freqs, fft_x, color="tab:red", linewidth=0.8)
    ax2.set_xlim(0, rate / 2.0)
    ax2.set_title(f"FFT Spectrum (Nyquist = {rate / 2.0:.1f} Hz)")
    ax2.set_xlabel("Frequency (Hz)")
    ax2.set_ylabel("Amplitude (m/s²)")
    ax2.grid(True, alpha=0.3)

    plt.tight_layout()
    out_png = args.out or (os.path.splitext(args.bin_path)[0] + "_plot.png")
    plt.savefig(out_png, dpi=150)
    print(f"Saved plot: {out_png}")


if __name__ == "__main__":
    main()

