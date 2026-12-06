"""
Raw binary waveform writer for IAA Condition Monitoring.
Saves unmodified little-endian interleaved int16 (X, Y, Z) samples
with a fixed binary header and a matching .json metadata sidecar.
"""
import json
import os
import struct
import time
from datetime import datetime, timezone

RAW_MAGIC = b"IAA1"
RAW_VERSION = 1
# Fixed 68-byte header:
# 4s magic, H version, H axes, I rate_hz, f scale_ms2_per_lsb, d start_time_unix,
# Q sample_count, I dropped_count, 32s asset_id (utf-8 null-padded)
HEADER_FMT = "<4sHHIfdQI32s"
HEADER_SIZE = struct.calcsize(HEADER_FMT)  # 68 bytes


class RawBurstWriter:
    """Writes one .bin + .json sidecar per burst/session."""

    def __init__(self, base_raw_dir: str, asset_id: str, rate_hz: int, scale_ms2_per_lsb: float):
        self.base_raw_dir = os.path.expanduser(base_raw_dir)
        self.asset_id = asset_id
        self.rate_hz = int(rate_hz)
        self.scale = float(scale_ms2_per_lsb)
        self.axes = 3
        self.start_time = time.time()
        self.sample_count = 0
        self.dropped_count = 0

        now = datetime.now(timezone.utc).astimezone()
        date_str = now.strftime("%Y%m%d")
        ts_str = now.strftime("%Y%m%dT%H%M%SZ")
        self.target_dir = os.path.join(self.base_raw_dir, f"test_{asset_id}_{date_str}", "vibration_raw")
        os.makedirs(self.target_dir, exist_ok=True)

        stem = f"{asset_id}_{ts_str}_{self.rate_hz}Hz"
        self.bin_path = os.path.join(self.target_dir, f"{stem}.bin")
        self.json_path = os.path.join(self.target_dir, f"{stem}.json")

        self._f = open(self.bin_path, "wb")
        self._write_header()

    def _write_header(self):
        self._f.seek(0)
        asset_bytes = self.asset_id.encode("utf-8")[:32].ljust(32, b"\x00")
        hdr = struct.pack(
            HEADER_FMT,
            RAW_MAGIC,
            RAW_VERSION,
            self.axes,
            self.rate_hz,
            self.scale,
            self.start_time,
            self.sample_count,
            self.dropped_count,
            asset_bytes,
        )
        self._f.write(hdr)
        self._f.seek(0, os.SEEK_END)

    def write_samples(self, raw_bytes: bytes, dropped: int = 0):
        """Append unmodified little-endian int16 X,Y,Z bytes (6 bytes per sample)."""
        if not raw_bytes:
            return
        self._f.write(raw_bytes)
        self.sample_count += len(raw_bytes) // (self.axes * 2)
        self.dropped_count += int(dropped)

    def close(self):
        """Update header counts, flush/fsync .bin, and write .json sidecar."""
        if self._f is None:
            return
        self._write_header()
        self._f.flush()
        os.fsync(self._f.fileno())
        self._f.close()
        self._f = None

        meta = {
            "magic": RAW_MAGIC.decode("ascii"),
            "version": RAW_VERSION,
            "asset_id": self.asset_id,
            "rate_hz": self.rate_hz,
            "scale_ms2_per_lsb": self.scale,
            "axes": self.axes,
            "start_time_unix": self.start_time,
            "sample_count": self.sample_count,
            "dropped_count": self.dropped_count,
            "bin_file": os.path.basename(self.bin_path),
        }
        with open(self.json_path, "w", encoding="utf-8") as jf:
            json.dump(meta, jf, indent=2)
            jf.flush()
            os.fsync(jf.fileno())

