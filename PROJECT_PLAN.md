# Condition Monitoring App (IAA) — Master Project Plan & Roadmap

## Phase 1: Frontend Development (Completed)
- [x] Build initial UI prototype and evaluate dashboard layout.
- [x] Set up React SPA structure (`frontend-react/`) with Vite and React 19.
- [x] Implement all operational views:
  - Overview (KPI sparklines, main trend chart, active alerts, sensor status table).
  - Real-Time Monitoring (Dial gauges, 1 Hz multi-channel feed, FFT frequency spectrum).
  - Historical Trends (1D, 7D, 30D rolling telemetry from FastAPI).
  - ML Models & Predictions (Live anomaly score, RUL prognosis, fault matrix).
  - Alerts & Incidents (Severity filtering and alert acknowledgment).
  - Asset Comparison & Extended Statistical Analysis (Mean, min, max, std dev).
  - Test Design (Custom component configuration and system load profiling).
  - Authentication (Login, Register, Forgot Password with persistent session).
- [x] Establish custom Vanilla CSS design system (Dark mode, glassmorphism, responsive).

## Phase 2: Backend Infrastructure & API (Completed)
- [x] Deploy Mosquitto MQTT Broker (port 1883) via Docker.
- [x] Deploy TimescaleDB / PostgreSQL (port 5432) and Redis (port 6379) via Docker.
- [x] Build FastAPI Backend (`backend/app/main.py`) with telemetry and equipment routers.
- [x] Implement WebSocket `TelemetryHub` in FastAPI for real-time bi-directional streaming.
- [x] Implement PostgreSQL database models with Argon2 password hashing for admin/user roles.

## Phase 3: Hardware Ingestion & Direct USB Streaming (Completed)
- [x] **C/C++ Firmware Sketch**: Authored `firmware/xiao_condition_node/xiao_condition_node.ino` with 5-minute deep sleep timer and 10-second burst acquisition (vibration, temp, battery level).
- [x] **Flashing & Verification**: Compiled and flashed sketch to Seeed Studio XIAO microcontroller. The program is stored in non-volatile flash memory and runs immediately upon USB connection without re-flashing.
- [x] **Gateway USB Serial Ingestion**: Created `gateway/rpi_publisher.py` with auto-reconnecting serial reader (`pyserial`) supporting macOS (`/dev/cu.usbmodem*`) and Linux (`/dev/ttyACM*`).
- [x] **End-to-End Live Verification**: Verified live streaming from Seeed Studio XIAO $\rightarrow$ USB Serial $\rightarrow$ `rpi_publisher.py` $\rightarrow$ Mosquitto MQTT $\rightarrow$ FastAPI WebSocket $\rightarrow$ React SPA dashboard.

## Phase 4: Telemetry Stabilization & Multi-Sensor Hardware Auto-Detection (Completed)
- [x] **Glitch Resolution**: Pre-seeded rolling buffers with 20 baseline points to eliminate blank sparklines and chart dropouts.
- [x] **Hardware Heartbeat Watchdog**: Dashboard dynamically displays `Live WS (RPi 5)` when live packets stream and `Hardware Offline` when the microcontroller is unplugged.
- [x] **Custom Asset Persistence**: Custom test designs created in `Test Design` persist in `localStorage` across reloads and execute virtual telemetry simulations with their configured baseline parameters.
- [x] **Multi-Sensor Hardware Auto-Detection**: Firmware natively reads the unique silicon chip ID (`xiao_nrf54l15::Ficr::deviceId()`) to dynamically identify twin Seeed Studio XIAO boards (`xiao-xxxx`) without firmware collisions.
- [x] **Per-Asset Zero/Null Isolation**: Synchronous state render isolation guarantees that unconnected machines instantly display pure 0/null values without transient 1-second switching glitches.
- [x] **Dynamic Routing & Renaming**: Gateway routes packets by board ID, and the React frontend auto-registers any newly detected sensor node into the machine dropdown and Test Design for live renaming.

---

## Phase 5: Wireless Bluetooth (BLE) & Multi-Node Concurrent Streaming (Completed)
- [x] **Firmware Dual-Mode (BLE + USB)**: Integrated Nordic UART Service (NUS) with `Bluefruit52Lib` in `xiao_condition_node.ino` for cable-free telemetry transmission with Apple/Linux compliant intervals.
- [x] **Silicon Device ID Auto-Detection**: Firmware queries hardware FICR registers (`xiao_nrf54l15::Ficr::deviceId()`), guaranteeing duplicate boards self-assign unique IDs without code collision.
- [x] **Gateway BLE Ingestion**: Implemented asynchronous Bluetooth LE scanner/receiver in `gateway/rpi_publisher.py` (via `bleak`), verified live wireless reception (`[BLE-WIRELESS]`) and MQTT forwarding.
- [x] **Multi-Node Concurrency**: Upgraded BLE gateway with asynchronous client pooling to stream from multiple wireless sensor nodes simultaneously.
- [x] **Microcontroller Flash Permanence**: Verified code retention across power cycles; sensors start transmitting wirelessly upon coin-cell battery insertion.
- [x] **Physical Sensor Verification**: Verified live streaming with physical coin-cell node `IAA-xiao-bafdedc8` (`Sensor Node (BAFDEDC8)`).
- [x] **Automation & Clean Auth**: Integrated BLE daemon into `start.sh` / `stop.sh` and set default clean login screen display.
- [x] **Purge Mock Defaults**: Purged `test-rig-a` and mock data entirely; live stream defaults dynamically to discovered hardware nodes (e.g. `Sensor Node (BAFDEDC8)`).
- [x] **Auto-Focus Switcher**: Implemented dynamic live stream auto-focus in `DashboardPage.jsx` and `useSensorData.jsx`; the UI automatically locks onto any newly discovered streaming hardware sensor node if the current machine is offline.

---

## Phase 5.6: Physics Kinematics & 12.8 kHz Ingestion Pipeline (Completed)
- [x] **Unit Conversion (mm/s to m/s)**: Standardized SI velocity units across the gateway, backend WebSocket hub, and React SPA views (Overview, Real-Time Monitoring, Trends, Comparison, ML Models, and AI Assistant).
- [x] **ISO 10816 Standard Thresholds**: Updated threshold classification to ISO 10816 velocity limits (<0.0028 m/s Good, >0.0045 m/s Warning, >0.0071 m/s Critical).
- [x] **Numerical Derivative for Acceleration**: Implemented $a = \frac{dv}{dt}$ discrete differentiation in `gateway/rpi_publisher.py` and backend, rendering dual live Acceleration ($a_x, a_y$ in $\text{m/s}^2$ and $g$) and Velocity ($v_x, v_y$ in $\text{m/s}$) gauges and multi-channel feeds.
- [x] **12.8 kHz Sampling Rate & FFT**: Configured 12.8 kHz burst sampling capability with FFT spectrum analyzer displaying full 6.4 kHz Nyquist bandwidth and bearing defect harmonic frequency bands (BPFO, 1X, 2X, resonances).
- [x] **ADXL382 Hardware Interface**: Reversed carrier board routing and implemented dedicated bit-banging SPI transceiver for pins D0 (SCK), D1 (MOSI), D2 (MISO), D3 (CS), with D5 load switch driven HIGH. Configured registers (DIG_EN 0xF0 for simultaneous XYZ+Temp, OP_MODE 0x0C for High Performance mode) with physics formulas (Temp offset 295 LSB, scale 10.2 LSB/°C; Accel 2000 LSB/g in 15g mode) and motion-derived RPM (0 RPM when stationary on desk), completely eliminating synthetic sine waves and static fallbacks.

---

## Phase 5.7: Multi-Sensor Grounding & Selection Isolation (Completed)
- [x] **Machine Selection Isolation**: Fixed auto-focus hijacking in `useSensorData.jsx`; manually selected machines are now strictly preserved in the dropdown without glitching back to streaming sensors.
- [x] **Continuous 2 Hz Telemetry**: Restored continuous active sensor acquisition in `xiao_condition_node.ino` calling `readAllSensors()`, enabling dynamic acceleration, velocity integration, and motion-based RPM detection.
- [x] **ADS1220 24-bit ADC & PT100 Temperature Probe**: Integrated SPI driver for Texas Instruments ADS1220 (D6-D10) reading the 3-wire PT100 RTD probe connected to J2 terminal block with automatic fallback to ADXL382 on-chip thermal sensor.

## Phase 5.8: Precision PT100 Callendar-Van Dusen & Ratiometric Signal Chain (Completed)
- [x] **IEC 60751 Callendar-Van Dusen Conversion**: Integrated high-precision Newton-Raphson solver for sub-0.1 °C temperature conversion across -200 °C to +850 °C ($A = 3.9083 \times 10^{-3}$, $B = -5.775 \times 10^{-7}$, $C = -4.183 \times 10^{-12}$).
- [x] **Hardware Ratiometric Signal Chain**: Configured $R_{REF} = 1650\,\Omega$ and Gain = 8 ratiometric formula, shared SPI bus architecture (D0=SCK, D1=MOSI, D2=MISO, D7=CS), and Core 1.0.22 10-bit battery divider ADC diagnostics.
- [x] **Kinematics Transient Protection**: Eliminated false disconnect dropouts and flatlines during sensor movement/tilting by adding resilient temperature smoothing and active burst state validation in `LiveTelemetryView.jsx`.

## Phase 5.11: Physical Raspberry Pi 5 Dedicated Gateway & Standalone AP (Completed)
- [x] **Headless Deployment**: Deployed `gateway/rpi_publisher.py` directly to the Raspberry Pi 5 (`192.168.0.107`) on Gigabit Ethernet and 64-bit Debian OS.
- [x] **Automated Background Service**: Configured and activated `condition-monitor-gateway.service` systemd daemon for automatic headless boot recovery and live connection to central broker (`192.168.0.102:1883`).
- [x] **Native Wireless Samba File Sharing**: Configured Samba SMB daemon (`smb://192.168.0.107/IAA-Data` and `smb://10.42.0.1/IAA-Data`), allowing immediate wireless browsing and extraction of test CSV logs inside macOS Finder without removing the SD card.
- [x] **Standalone Autonomous Hotspot**: Configured permanent autonomous standalone field hotspot (`IAA-Condition-Monitor`, WPA2-PSK `Admin123`, IP `10.42.0.1`) enabling 100% offline edge acquisition and zero-configuration lab/university field deployment without external router dependencies.
- [x] **Dual-Node Power Integrity Grounding**: Diagnosed CR2032 coin-cell internal impedance and source drop under peak BLE TX and dual SPI sensor loads; transitioning to external supply eliminated brownouts and achieved sustained multi-node concurrent streaming.

## Phase 5.12: High-Rate 12.8 kHz Waveform Logging & Samba Pipeline (Completed)
- [x] **High-Rate Waveform Reconstruction**: Upgraded `gateway/rpi_publisher.py` to high-rate discrete waveform logger: reconstructs full raw point-by-point time-series matching the configured sampling rate (e.g. 12,800 Hz produces 12,800 discrete rows per second with microsecond timestamps and genuine physical sensor noise floor).
- [x] **Live Disk Verification**: Produced over 290,000 raw discrete points in under 2 minutes at 12.8 kHz, stored under `sdcard_data/test_<asset>_<date>/vibration_acceleration/` and shared over Samba (`[IAA-Data]`).
- [x] **Edge Multi-Rate Decomposition**: Decoupled high-bandwidth raw waveform preservation (12.8 kHz on SD card/Samba) from low-bandwidth responsive live dashboard telemetry (2 Hz on WebSocket), preventing browser freezes while providing high-resolution datasets for MATLAB/Python FFT research.
- [x] **Strict Admin-Governed Streaming**: Enforced strict opt-in streaming on startup; nodes remain discovered in standby and drop telemetry until the administrator explicitly clicks "Stream Node" in Test Design.

## Phase 5.13: True Hardware-Sampled 10-Second BLE Raw NumPy Burst Pipeline (Completed)
- [x] **Genuine ADXL382 Framed BLE Bursts**: Implemented CRC32-verified binary burst framing (`0xAA 0x55 I A`, 32 `int16` XYZ samples per packet) in `xiao_condition_node.ino` over chunked 4,096-sample internal SRAM buffers with datasheet-verified ODR configuration (`1,000`, `8,000`, `16,000` Hz) and on-chip 1,024-point dB FFT.
- [x] **10-Second Atomic NumPy (`.npy` + `.json`) Storage**: Verified zero-drop live wireless capture on `IAA-xiao-bafdedc8` into `sdcard_data/<asset_id>/acceleration/burst_<local_ts>_<rate>Hz.npy` (`(10000, 3)` at 1,000 Hz in ~21 s; `(80000, 3)` at 8,000 Hz in ~58 s; `(160000, 3)` at 16,000 Hz).
- [x] **Reliable BLE Control & Continuous 2 Hz Dashboard Feed**: Fixed `_gateway_event_loop` initialization in `--mode ble`, compact `<55 B` chunked BLE NUS command sync, scan-pause during GATT service discovery, and live 2 Hz dashboard telemetry derived directly from incoming raw ADXL382 burst frames.
- [x] **Codebase Hygiene**: Purged dead PSRAM bit-bang stubs, duplicate 2 Hz summary `.npy` writers, hardcoded `12.8 kHz` labels, and `.bak` files.

## Phase 5.14: Smooth 2 Hz Live PT100 Telemetry Interleaving & Dedicated Temperature NumPy Pipeline (Completed)
- [x] **Sub-0.5 s Chunked Capture & Live PT100 Interleaving**: Capped ADXL382 burst chunks to `<= 0.5 s` and interleaved genuine 2 Hz `readAllSensors()` PT100 probe readings (`0.01 °C` resolution) between BLE raw frames so dashboard gauges, sparklines, and temperature curves respond smoothly without pausing during 10 s burst transfers.
- [x] **Dedicated Temperature NumPy Storage**: Persist real 2 Hz PT100 RTD measurements into `sdcard_data/<asset_id>/temperature/temp_<local_ts>_2Hz.npy` (`float64` shape `(M, 3)`: `[unix_timestamp_s, elapsed_sec, temp_celsius]`) + `.json` sidecar, alongside continuous 1 Hz live FFT updates during raw bursts.

## Phase 6: Machine Learning Pipeline & Background Processing
*Goal: Transition from baseline anomaly rules to automated ML inference on live telemetry batches.*
- [ ] Configure Celery background workers connected to Redis task broker.
- [ ] Implement inference worker for LSTM Autoencoder (unsupervised reconstruction error anomaly detection).
- [ ] Implement XGBoost classifier for multi-fault identification (Bearing Defect
, Misalignment, Imbalance, Looseness).
- [ ] Compute Remaining Useful Life (RUL) estimation curve based on degradation trajectory.
- [ ] Stream ML predictions and trigger automated alerts in TimescaleDB and the React UI.

## Phase 7: Production Cloud / On-Premises Deployment
*Goal: Package and deploy the application for multi-user access across HS Aalen.*
- [ ] Dockerize the React SPA (Nginx multi-stage build) or deploy to Vercel/Cloudflare Pages edge.
- [ ] Containerize full backend stack with production Docker Compose (FastAPI, Mosquitto, TimescaleDB, Redis, Celery).
- [ ] Configure reverse proxy (Nginx or Caddy) with TLS/SSL encryption for HTTPS and WSS.
- [ ] Handover documentation, user manual, and operational guides for researchers and operators.
