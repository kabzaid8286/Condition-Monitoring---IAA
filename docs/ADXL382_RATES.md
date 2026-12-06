# ADXL382 & XIAO Hardware Capabilities Verification

## 1. Microcontroller Target
- **Board in Firmware (`xiao_condition_node.ino`)**: Seeed Studio XIAO nRF54L15 (`ARDUINO_ARCH_NRF54L15CLEAN`, 256 KB SRAM, 1.5 MB NVM).
- **Note**: Prompt references nRF52840 (also 256 KB SRAM); RAM budget calculations below apply identically to 256 KB SRAM.

## 2. Analog Devices ADXL382 Specifications (Datasheet Verified)
- **Measurement Axes**: 3-axis (X, Y, Z), 16-bit signed (`int16_t`) output per axis (6 bytes/sample).
- **Supported Output Data Rates (ODR)**:
  - **High-Performance (HP) Mode**: `16,000 Hz` (max ODR), `8,000 Hz`, `4,000 Hz`, `2,000 Hz`, `1,000 Hz`, `500 Hz` (via `FILTER` / `OP_MODE` register).
  - **Low-Power (LP) Mode**: `4,000 Hz` down to `125 Hz`.
  - **Note on `12,800 Hz`**: **12,800 Hz is NOT a native ADXL382 ODR.** The ADXL382 supports `16,000 Hz` and `8,000 Hz` natively (nearest supported rates).
- **On-Chip FIFO**:
  - **Depth**: **320 samples** (3-axis) = 960 16-bit entries = **1,920 bytes** (or 1,024 bytes depending on channel/status configuration).
  - At `8,000 Hz`, 320 samples = `40 ms` of buffering.
  - At `16,000 Hz`, 320 samples = `20 ms` of buffering.
- **SPI Interface**:
  - **Max SPI Clock**: **10 MHz** (hardware SPIM required for high-rate FIFO draining; bit-banged SPI cannot sustain 8–16 kHz reliably).
  - **Current Firmware**: Uses bit-banged SPI on `D0` (SCK), `D1` (MOSI), `D2` (MISO), `D3` (CS).

## 3. Data Rate & RAM Budget Analysis
| Sampling Rate (Hz) | Bytes/Sample (3-axis int16) | Raw Bandwidth | 10s Burst Size | Fits in 256 KB SRAM? |
| :--- | :--- | :--- | :--- | :--- |
| **1,000 Hz** | 6 B | 6.0 KB/s | 60 KB | **Yes** (~180 KB free for BLE stack + app) |
| **2,000 Hz** | 6 B | 12.0 KB/s | 120 KB | **Yes** (~120 KB free) |
| **4,000 Hz** | 6 B | 24.0 KB/s | 240 KB | **No** (exceeds free SRAM after BLE/RTOS) |
| **8,000 Hz** | 6 B | 48.0 KB/s | 480 KB | **No** (exceeds total 256 KB SRAM) |
| **16,000 Hz** | 6 B | 96.0 KB/s | 960 KB | **No** (exceeds total 256 KB SRAM) |

## 4. Conclusion & Architecture Decision
1. **12.8 kHz is not a native ADXL382 ODR**; `8,000 Hz` and `16,000 Hz` are native.
2. **A 10-second burst at 8 kHz (480 KB) or 16 kHz (960 KB) cannot fit in 256 KB internal SRAM.**
3. **BLE Throughput Gate**:
   - Before selecting final supported rates for `TestDesignView.jsx`, we must measure sustained macOS CoreBluetooth -> XIAO NUS throughput over 60 seconds.
   - If sustained BLE throughput is `< 48 KB/s` (typical for macOS CoreBluetooth with 15–30 ms connection intervals), **live raw streaming of 8 kHz (48 KB/s) or 16 kHz (96 KB/s) is not possible without packet loss**.
   - In that case, we either:
     - Buffer shorter bursts in RAM (e.g., `160 KB` = `20s @ 1 kHz`, `10s @ 2 kHz`, `3.3s @ 8 kHz`) and transfer reliably with CRC + retransmit during the sleep window, OR
     - Restrict dashboard rates to what is proven lossless.
