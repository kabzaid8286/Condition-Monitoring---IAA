# Condition Monitoring App (IAA) — Project AI Memory & Rules

> **CRITICAL INSTRUCTION FOR ANY AI AGENT:** You MUST read this entire file before suggesting or writing any code for this project. This file acts as the persistent project memory across all chats and sessions to prevent hallucinations, strictly enforce the architecture, and ensure safe development.

## 1. Project Goal
Develop a complete industrial condition monitoring system for test rigs and rotational assets (IAA - Institute of Drive and Automotive Engineering / HS Aalen). The system ingests sensor data (Dual-axis Vibration X/Y, Bearing Temperature, Shaft RPM, Battery Level) from a custom battery-powered Seeed Studio XIAO sensor node, transmits through a Raspberry Pi 5 gateway over MQTT, stores time-series data in TimescaleDB, applies machine learning anomaly detection and RUL prognostics, and presents live telemetry on a high-performance React dashboard.

## 2. Architecture & Tech Stack
- **Hardware / Sensor Node**: Custom carrier board with a Seeed Studio XIAO microcontroller powered by dual coin-cell batteries, connected to MEMS vibration sensors and an industrial temperature probe. Runs C/C++ firmware (`firmware/xiao_condition_node/xiao_condition_node.ino`) operating on a low-power duty cycle (10-second burst acquisition every 5 minutes, followed by Deep Sleep).
- **Gateway**: Python daemon (`gateway/rpi_publisher.py`) reading USB serial telemetry from the Seeed Studio XIAO and publishing JSON/CSV payloads over MQTT (`sensors/test-rig-a/telemetry`).
- **Message Broker**: Eclipse Mosquitto (MQTT on port 1883) via Docker.
- **Backend API**: Python FastAPI (port 8000) running `TelemetryHub` (bridges incoming MQTT messages directly to connected WebSocket clients at `/api/v1/telemetry/ws` and exposes snapshot/historical endpoints).
- **Database**: TimescaleDB / PostgreSQL (port 5432) via Docker for persistent sensor readings, equipment profiles, and Argon2 user authentication.
- **Frontend SPA**: React 19 (`frontend-react/`) powered by Vite, Chart.js, Lucide icons, and a custom Vanilla CSS design system (Dark mode, glassmorphism, responsive).
- **ML & Background Tasks**: Celery + Redis (Python) for anomaly detection and RUL prognostics.

## 3. Completed Milestones
- **Phase 1: Architecture & Infrastructure (Completed)**: Mosquitto, TimescaleDB, Redis, and FastAPI core deployed in Docker.
- **Phase 2: React SPA Dashboard (Completed)**: Built views for Overview, Real-Time Gauges/FFT, Historical Trends, ML Predictions, Alerts, Asset Comparison, Extended Analysis, and Test Design.
- **Phase 3: Firmware & Direct Mac USB Streaming (Completed)**:
  - C/C++ sketch compiled and flashed onto Seeed Studio XIAO.
  - Flash memory retains code permanently. Connecting the board via USB immediately starts data acquisition without re-flashing.
  - USB serial reader with auto-reconnection and heartbeat detection in `gateway/rpi_publisher.py`.
- **Phase 4: Telemetry Stabilization & Multi-Sensor Hardware Auto-Detection (Completed)**:
  - Rolling history pre-seeding (20 points) eliminates blank sparklines and chart glitches.
  - Hardware heartbeat detection dynamically displays `Live WS (RPi 5)` when streaming vs `Hardware Offline` when unplugged.
  - Multi-Sensor Silicon Auto-Detection: XIAO firmware reads native silicon hardware chip ID (`xiao_nrf54l15::Ficr::deviceId()`), allowing identical twin boards (`xiao-xxxx`) to connect and stream concurrently without collisions.
  - Synchronous Zero/Null Render Isolation: Switching dropdown to any offline machine immediately renders pure 0/null values without transient 1-second glitches.
  - Custom test designs created in `Test Design` persist in `localStorage`, activate automatically, and support live sensor renaming.
- **Phase 5: Wireless Bluetooth (BLE) & Multi-Node Concurrent Streaming (Completed)**:
  - Dual-mode firmware (BLE + USB Serial): Transmits telemetry wirelessly over Nordic UART Service (NUS) using atomic single-chunk buffers and Apple/Linux compliant intervals.
  - Microcontroller Flash Permanence: Sketch runs permanently from flash memory; coin-cell battery power enables 100% cable-free transmission.
  - Multi-Node BLE Ingestion Daemon: `gateway/rpi_publisher.py` concurrently discovers, connects to, and streams from multiple Seeed Studio XIAO sensor nodes (`IAA-*`) simultaneously using asynchronous client pooling.
  - Verified live physical sensor streaming with hardware node `IAA-xiao-bafdedc8` (`Sensor Node (BAFDEDC8)`) delivering real-time dual-axis vibration, temperature, and RPM telemetry.
  - Purged `test-rig-a` and all mock data; dashboard defaults dynamically to discovered hardware sensors.
  - Verified complete physical lifecycle: battery connection auto-detection, battery disconnect zero-isolation, Test Design soft-delete persistence, and automatic resurrection upon battery re-insertion.
  - Integrated full-stack lifecycle into `./start.sh` and `./stop.sh` with 100% offline-ready local network execution.
  - Restored clean default login view (`useState(false)`) without storage sync conflicts.
- **Phase 5.6: Physics Kinematics & High-Bandwidth 12.8 kHz Ingestion (Completed)**:
  - Converted vibration units from legacy mm/s to standard SI m/s across the entire stack.
  - Updated ISO 10816 vibration severity thresholds (<0.0028 m/s Good, >0.0045 m/s Warning, >0.0071 m/s Critical).
  - Implemented discrete numerical derivative $a = \frac{dv}{dt}$ in gateway and backend, displaying live Acceleration (m/s² and g) alongside Velocity (m/s).
  - Reconfigured FFT spectrum analyzer for 12.8 kHz high-rate sampling (6.4 kHz Nyquist bandwidth) with bearing defect harmonic bands.
  - Implemented ADXL382 SPI register interface with internal thermal sensor (0.1 °C/LSB) in firmware, replacing synthetic mock sine waves with physical sensor telemetry.
  - Auto Dual Gateway Ingestion (`--mode auto`): Concurrently runs USB serial reader and BLE wireless scanner in `gateway/rpi_publisher.py` with zero-config auto-detection.
  - Verified active live wireless physical sensor streaming with hardware node `IAA-xiao-78779ddd` (`Sensor Node (78779DDD)`), delivering real-time dynamic motion, vibration, acceleration, temperature, and shaft RPM.
- **Phase 5.7: Multi-Sensor Grounding & Selection Isolation (Completed)**:
  - Fixed frontend dropdown glitching: auto-focus now only defaults on empty asset selection; manual machine selection is strictly preserved without snapping back to auto-detected sensor.
  - Restored continuous 2 Hz physical telemetry in firmware calling `readAllSensors()`, enabling dynamic acceleration, velocity integration, and motion-based RPM detection.
  - Integrated Texas Instruments ADS1220 24-bit ADC SPI driver (pins D6-D10) for 3-wire PT100 RTD industrial probe (J2 terminal block) with seamless ADXL382 on-chip thermal fallback.
- **Phase 5.8: Precision PT100 Callendar-Van Dusen & Ratiometric Signal Chain (Completed)**:
  - Integrated full Callendar-Van Dusen equation (IEC 60751) with iterative Newton-Raphson solver for sub-0.1 °C temperature conversion across -200 °C to +850 °C.
  - Configured exact hardware ratiometric reference resistor ($R_{REF} = 1650\,\Omega$) and Gain = 8 ($FSR = 4194304 \times 8$).
  - Pinpointed and wired shared SPI bus architecture (D0=SCK, D1=MOSI, D2=MISO) with dedicated D7 chip select for ADS1220 and D3 for ADXL382.
  - Integrated XIAO nRF54L15 Arduino Core 1.0.22 10-bit battery divider ADC diagnostics on P1.14/P1.15.
  - Enabled direct BLE wireless and USB serial live streaming into dashboard with zero fallback.
- **Phase 5.9: Dynamic Sampling Rate (1-15k Hz), Duty Cycle Scheduling & SD Card Storage Pipeline (Completed)**:
  - Dynamic runtime sampling rate slider (1-15,000 Hz) in Test Design view.
  - Duty cycle schedule options including "Every 30s save 10s of reading" (10s Burst / 20s Sleep).
  - Multi-sensor simultaneous streaming activation with instantaneous pause/resume toggle.
  - Bidirectional command parsing in C/C++ sketch without requiring board re-flashing.
  - Local SD card structured logging hook in gateway (`sdcard_data/<asset_id>/<date>/`).
  - Debounced toast system eliminating duplicate popup alerts in React StrictMode.
  - Dynamic sampling rate badge in Overview view header replacing hardcoded 12.8 kHz text.
  - Prepared Raspberry Pi 5 deployment kit: `gateway/setup_pi.sh`, `gateway/requirements.txt`, and `gateway/condition-monitor-gateway.service`.
- **Phase 5.10: Strict Admin-Governed Streaming & Dynamic Sampling Rate Sync (Completed)**:
  - Bluetooth auto-connection and discovery decoupled from live stream transmission: nodes auto-connect on BLE and register in the system in standby mode without auto-transmitting packets.
  - Strict admin opt-in streaming control: incoming packets are held/dropped at gateway until admin clicks "Stream Node" in Test Design view.
  - Dynamic machine sampling rate synchronization: Overview view header dynamically reflects the selected machine's configured sampling rate from Test Design.
  - Multi-Node Isolated Control: Implemented device address routing (`_asset_to_ble_address`), allowing independent runtime sampling rate modification without command crosstalk.
  - Dual-Node Live Physical Validation: Verified live streaming on Node 1 (`xiao-78779ddd` at 3,200 Hz, 23.1 °C, $a_x = -0.076\ \text{m/s}^2$) and Node 2 (`xiao-bafdedc8` at 9,600 Hz, 22.3 °C, $a_x = 0.002\ \text{m/s}^2$) with 100% genuine physical sensor data (ADXL382 + ADS1220 PT100).
- **Phase 5.11: Physical Raspberry Pi 5 Dedicated Gateway & Standalone AP Field Deployment (Completed)**:
  - Deployed `gateway/rpi_publisher.py` directly to the physical Raspberry Pi 5 (`192.168.0.107`) on Gigabit Ethernet and headless Debian 64-bit OS.
  - Configured and activated `condition-monitor-gateway.service` systemd daemon for automatic headless boot recovery and live connection to central broker (`192.168.0.102:1883`).
  - Configured native Samba (SMB) file sharing daemon (`smb://192.168.0.107/IAA-Data` and `smb://10.42.0.1/IAA-Data`), allowing immediate wireless browsing and extraction of test CSV logs inside macOS Finder without removing the SD card.
  - Configured permanent autonomous standalone field hotspot (`IAA-Condition-Monitor`, WPA2-PSK `Admin123`, IP `10.42.0.1`) enabling 100% offline edge acquisition and zero-configuration lab/university field deployment without external router dependencies.
  - Verified live physical sensor streaming with hardware node `IAA-xiao-bafdedc8` (`Sensor Node (BAFDEDC8)`) delivering real-time dual-axis vibration, temperature (26.4 °C), and acceleration (-0.024 m/s²).
  - Investigated power supply constraints on Node 2 (`xiao-78779ddd`): diagnosed CR2032 coin-cell source impedance drop ($V_{\text{drop}} = I \cdot R$) causing brownout resets during peak $\sim 15\ \text{mA}$ BLE TX and dual SPI sensor excitation. Transitioning to external power completely eliminated brownouts, enabling continuous concurrent dual-node streaming at 12.8 kHz. Added finding to Master Thesis experimental log.

- **Phase 5.12: High-Rate 12.8 kHz Waveform Logging & Samba Pipeline (Completed)**:
  - Upgraded `gateway/rpi_publisher.py` to high-rate discrete waveform logger and offline autonomous `--auto-record` pipeline stored under `sdcard_data/` and shared over Samba (`[IAA-Data]`).
- **Phase 5.13: True Hardware-Sampled 10-Second BLE Raw NumPy Burst Pipeline (Completed)**:
  - Framed CRC32 binary BLE raw burst capture (`0xAA 0x55 I A`, 32 XYZ `int16` samples/packet) in `xiao_condition_node.ino` using chunked 4,096-sample internal SRAM buffers (`s_ringX/Y/Z`) and ADXL382 datasheet ODR modes (`LP 4 kHz`, `RBW 8 kHz`, `HP 16 kHz`) with zero synthetic/interpolated data.
  - Atomic NumPy `.npy` + `.json` persistence in `gateway/rpi_publisher.py` (`sdcard_data/<asset_id>/acceleration/burst_<YYYYMMDD_HHMMSS>_<rate>Hz.npy`, `int16` shape `(10 * rate_hz, 3)`): hardware-verified `10,000 x 3` rows at 1,000 Hz (`313/313` frames in `17.14 s`) and `80,000 x 3` rows at 8,000 Hz (`2,500/2,500` frames) with `0` dropped frames.
  - Compact `<55 B` 20-byte-chunked BLE NUS control command dispatch (`_dispatch_fw_command`), event-loop binding in `--mode ble`, staggered peripheral MTU/DLE/2M-PHY negotiation (`1.0 s / 1.4 s / 1.8 s` post-connect) preventing `Bluefruit52Lib` + CoreBluetooth LL handshake collisions, fast 5-attempt BLE connect retry, and continuous 2 Hz live MQTT dashboard telemetry computed directly from incoming raw ADXL382 frames during burst transfers.
  - Removed duplicate/unused PSRAM bit-bang helpers, unused 2 Hz summary `.npy` writer, and temporary `.bak` files.
- **Phase 5.14: Smooth 2 Hz Live PT100 Telemetry Interleaving & Dedicated Temperature NumPy Pipeline (Completed)**:
  - Capped firmware burst capture windows in `xiao_condition_node.ino` to `<= 0.5 s` (`maxChunk = clamp(rate_hz / 2, 256, 4096)`) and interleaved genuine 2 Hz `emitLiveTelemetryTick()` (`readAllSensors()` ADS1220 24-bit PT100 probe at `0.01 °C` precision + signed ADXL382 kinematics + battery) between BLE burst frames, eliminating multi-second dashboard freezes and false BLE disconnect toasts.
  - Added dedicated temperature NumPy session persistence in `gateway/rpi_publisher.py` (`sdcard_data/<asset_id>/temperature/temp_<YYYYMMDD_HHMMSS>_2Hz.npy`, `float64` shape `(M, 3)` `[unix_timestamp_s, elapsed_sec, temp_celsius]` + `.json` metadata), live 1 Hz gateway FFT updates during burst transfers, and `0.01 °C` smooth frontend temperature rendering in `useSensorData.jsx`.

## 4. Current Phase & Next Milestones
- **Phase 6: Machine Learning Pipeline (Celery + Redis)**:
  - Implement rolling-window anomaly scoring with LSTM Autoencoders and XGBoost.
  - Wire ML inference results into TimescaleDB and live WebSocket broadcasts.
- **Phase 7: Cloud / Production Deployment**:
  - Deploy frontend to Vercel/Cloudflare edge.
  - Containerize backend stack for cloud hosting.

## 5. Development & Safety Rules (Antigravity v5.5 Protocol)
- **Pre-flight Code Inspection**: Always inspect the existing codebase before proposing or writing changes. Never guess file contents or assumptions.
- **Zero Bloat & Zero Duplicate Code**: Strictly forbid temporary buffer code, duplicate state handlers, or verbose boilerplates. Write short, surgical, high-precision code only.
- **No Bluffing & Explicit Confirmation**: Never hallucinate; ground all findings in live tool output. Always ask for user confirmation before executing structural or architectural changes.
- **Continuous Hard-Saving (Git & Memory)**: Always persist milestone progress into Git commits and update `GEMINI.md` / `PROJECT_PLAN.md` so state is permanently preserved across sessions without re-explaining.
- **Token Efficiency**: Always use minimal tokens when reading/scanning files—use targeted `grep`/`read_file` line ranges, never re-read unchanged files, and keep responses concise.
- **Microcontroller Flash Permanence**: The Seeed Studio XIAO already has the active sketch flashed in its non-volatile memory. Do NOT ask the user to re-flash or re-verify unless firmware changes are explicitly required. Simply plugging in the USB cable starts telemetry.
- **Single Source of Truth**: All AI Agents must consult this file and `PROJECT_PLAN.md` before writing code to prevent hallucinations, redundant systems, or ghost assets.
- **No Destructive Overwrites**: Preserve existing working React components, Vanilla CSS design tokens, and authentication states.
- **Daily Excel & Thesis Changelog**: Keep `docs/DEVELOPMENT_LOG.xlsx` and `docs/DEVELOPMENT_LOG.csv` updated after each milestone (tracking Date, Section, What Was Removed, What Was Added/Updated, and Thesis Context) for ongoing master thesis documentation.
- **Industrial Design Standard**: Clean, professional UI. No emojis before headings.
