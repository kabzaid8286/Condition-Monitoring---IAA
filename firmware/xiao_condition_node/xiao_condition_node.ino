
/**
 * Condition Monitoring App (IAA / HS Aalen)
 * Seeed Studio XIAO nRF54L15
 *
 * Hardware:
 *   - ADXL382 accelerometer via bit-banged SPI
 *   - ADS1220 24-bit ADC with PT100 3-wire RTD via SPI
 *   - BLE Nordic UART Service (NUS)
 *   - Sensor power switch on D5
 *
 * Battery:
 *   - VBAT_EN: P1.15
 *   - VBAT_READ: A7 / P1.14
 *   - XIAO nRF54L15 Arduino core 1.0.22
 *
 * ADS1220:
 *   CONFIG0 = 0x66
 *   CONFIG1 = 0x04
 *   CONFIG2 = 0x55
 *   CONFIG3 = 0x70
 *
 * PT100:
 *   RREF1 = 1650 ohms
 *   IEC 60751 Callendar-Van Dusen conversion
 *
 * NOTE:
 *   PT100 temperature conversion assumes that the physical PCB wiring
 *   matches the configured ADS1220 three-wire RTD measurement circuit.
 */

#include <Arduino.h>
#include <SPI.h>
#include <Wire.h>
#include <math.h>
#include <string.h>
#include <stdio.h>

#if defined(ARDUINO_ARCH_NRF54L15CLEAN)
#include <nrf54l15_hal_ficr.h>
#endif

// ============================================================================
// BLE CONFIGURATION
// Define HAS_BLE before telemetry functions use it.
// ============================================================================

#if defined(ARDUINO_ARCH_NRF54L15CLEAN) || defined(NRF52_SERIES)

#define HAS_BLE 1
#include <bluefruit.h>

static BLEUart bleuart;

#else

#define HAS_BLE 0

#endif

// ============================================================================
// HARDWARE PINOUT
// ============================================================================

#if defined(D5)
#define PIN_LOAD_SWITCH D5
#else
#define PIN_LOAD_SWITCH 5
#endif

#if defined(D0)
#define PIN_ADXL_SCK D0
#define PIN_ADXL_MOSI D1
#define PIN_ADXL_MISO D2
#define PIN_ADXL_CS D3
#else
#define PIN_ADXL_SCK 0
#define PIN_ADXL_MOSI 1
#define PIN_ADXL_MISO 2
#define PIN_ADXL_CS 3
#endif

#if defined(D7)
#define PIN_ADS_CS D7
#define PIN_ADS_SCK PIN_ADXL_SCK
#define PIN_ADS_MISO PIN_ADXL_MISO
#define PIN_ADS_MOSI PIN_ADXL_MOSI
#else
#define PIN_ADS_CS 7
#define PIN_ADS_SCK 0
#define PIN_ADS_MISO 2
#define PIN_ADS_MOSI 1
#endif

// ============================================================================
// DYNAMIC RUNTIME SENSOR CONFIGURATION (Adjustable via Dashboard / Serial / BLE)
// No re-flashing required!
// ============================================================================

#define BAUD_RATE 115200

// Dynamic sampling rate (Range: 1 Hz to 15,000 Hz)
static uint32_t s_samplingRateHz = 12800;

// Dynamic telemetry interval (calculated from sampling rate or explicit command)
static unsigned long s_sampleIntervalMs = 500UL;

// Dynamic duty cycle configuration
// 0 = continuous, 1 = 10s burst / 3s sleep, 2 = 10s burst / 5m sleep, 3 = 10s burst / 30s window (20s sleep)
static uint8_t s_dutyCycleMode = 0;
static unsigned long s_burstActiveDurationMs = 10000UL;
static unsigned long s_burstCyclePeriodMs = 30000UL;
static unsigned long s_cycleStartTime = 0;
#define PIN_PSRAM_CS   7
#define PIN_PSRAM_SCK  8
#define PIN_PSRAM_MISO 9
#define PIN_PSRAM_MOSI 10

static bool s_isStreamingActive = false;

#define ASSET_ID "auto"
#define ASSET_NAME "auto"

static const float PT100_RREF_OHMS = 1650.0f;
static const float ADS1220_GAIN = 8.0f;
static const float PT100_R0 = 100.0f;

static const float PT100_A = 3.9083e-3f;
static const float PT100_B = -5.775e-7f;
static const float PT100_C = -4.183e-12f;

static const float TEMP_FILTER_ALPHA = 0.25f;

static bool s_adxl382Detected = false;
static bool s_ads1220Detected = false;

// ============================================================================
// ADXL382 REGISTERS
// ============================================================================

#define ADXL38X_DEVID_AD 0x00
#define ADXL38X_DEVID_MST 0x01
#define ADXL38X_PART_ID 0x02

#define ADXL38X_XDATA_H 0x15
#define ADXL38X_XDATA_L 0x16
#define ADXL38X_YDATA_H 0x17
#define ADXL38X_YDATA_L 0x18
#define ADXL38X_ZDATA_H 0x19
#define ADXL38X_ZDATA_L 0x1A
#define ADXL38X_TDATA_H 0x1B
#define ADXL38X_TDATA_L 0x1C

#define ADXL38X_STATUS0 0x11
#define ADXL38X_FIFO_DATA 0x1D
#define ADXL38X_OP_MODE 0x26
#define ADXL38X_DIG_EN 0x27
#define ADXL38X_REG_RESET 0x2A
#define ADXL38X_FIFO_CFG0 0x30
#define ADXL38X_FIFO_CFG1 0x31

// ============================================================================
// ADXL382 BIT-BANGED SPI
// ============================================================================

static inline uint8_t adxl_spi_transfer(uint8_t data_out) {
  uint8_t data_in = 0;

  for (int i = 7; i >= 0; i--) {
    digitalWrite(PIN_ADXL_MOSI,
                 (data_out & (1 << i)) ? HIGH : LOW);

    for (volatile int d = 0; d < 8; d++) __NOP();

    digitalWrite(PIN_ADXL_SCK, HIGH);

    for (volatile int d = 0; d < 8; d++) __NOP();

    if (digitalRead(PIN_ADXL_MISO)) {
      data_in |= (1 << i);
    }

    digitalWrite(PIN_ADXL_SCK, LOW);

    for (volatile int d = 0; d < 8; d++) __NOP();
  }

  return data_in;
}

#define USE_HW_SPI 1
static char s_adxlDevidLog[96] = "";

static uint8_t adxl_read_reg(uint8_t reg) {
#if USE_HW_SPI
  SPI.beginTransaction(SPISettings(8000000, MSBFIRST, SPI_MODE0));
  digitalWrite(PIN_ADXL_CS, LOW);
  SPI.transfer((reg << 1) | 0x01);
  uint8_t val = SPI.transfer(0x00);
  digitalWrite(PIN_ADXL_CS, HIGH);
  SPI.endTransaction();
  return val;
#else
  digitalWrite(PIN_ADXL_CS, LOW);
  for (volatile int d = 0; d < 8; d++) __NOP();
  adxl_spi_transfer((reg << 1) | 0x01);
  uint8_t val = adxl_spi_transfer(0x00);
  digitalWrite(PIN_ADXL_CS, HIGH);
  for (volatile int d = 0; d < 8; d++) __NOP();
  return val;
#endif
}

static void adxl_write_reg(uint8_t reg, uint8_t val) {
#if USE_HW_SPI
  SPI.beginTransaction(SPISettings(8000000, MSBFIRST, SPI_MODE0));
  digitalWrite(PIN_ADXL_CS, LOW);
  SPI.transfer((reg << 1) | 0x00);
  SPI.transfer(val);
  digitalWrite(PIN_ADXL_CS, HIGH);
  SPI.endTransaction();
#else
  digitalWrite(PIN_ADXL_CS, LOW);
  for (volatile int d = 0; d < 8; d++) __NOP();
  adxl_spi_transfer((reg << 1) | 0x00);
  adxl_spi_transfer(val);
  digitalWrite(PIN_ADXL_CS, HIGH);
  for (volatile int d = 0; d < 8; d++) __NOP();
#endif
}

static void adxl_read_multi(uint8_t start_reg,
                            uint8_t *dest,
                            size_t count) {
#if USE_HW_SPI
  SPI.beginTransaction(SPISettings(8000000, MSBFIRST, SPI_MODE0));
  digitalWrite(PIN_ADXL_CS, LOW);
  SPI.transfer((start_reg << 1) | 0x01);
  for (size_t i = 0; i < count; i++) {
    dest[i] = SPI.transfer(0x00);
  }
  digitalWrite(PIN_ADXL_CS, HIGH);
  SPI.endTransaction();
#else
  digitalWrite(PIN_ADXL_CS, LOW);
  for (volatile int d = 0; d < 8; d++) __NOP();
  adxl_spi_transfer((start_reg << 1) | 0x01);
  for (size_t i = 0; i < count; i++) {
    dest[i] = adxl_spi_transfer(0x00);
  }
  digitalWrite(PIN_ADXL_CS, HIGH);
  for (volatile int d = 0; d < 8; d++) __NOP();
#endif
}

// ============================================================================
// ADS1220 SPI DRIVER
// ============================================================================

static inline uint8_t ads_spi_transfer(uint8_t data_out) {
  uint8_t data_in = 0;

  for (int i = 7; i >= 0; i--) {
    digitalWrite(PIN_ADS_MOSI,
                 (data_out & (1 << i)) ? HIGH : LOW);

    delayMicroseconds(4);

    digitalWrite(PIN_ADS_SCK, HIGH);

    delayMicroseconds(4);

    if (digitalRead(PIN_ADS_MISO)) {
      data_in |= (1 << i);
    }

    digitalWrite(PIN_ADS_SCK, LOW);

    delayMicroseconds(4);
  }

  return data_in;
}

static void ads_send_cmd(uint8_t cmd) {
  digitalWrite(PIN_ADS_CS, LOW);
  delayMicroseconds(10);

  ads_spi_transfer(cmd);

  delayMicroseconds(10);
  digitalWrite(PIN_ADS_CS, HIGH);
  delayMicroseconds(10);
}

static void ads_write_reg(uint8_t reg, uint8_t val) {
  digitalWrite(PIN_ADS_CS, LOW);
  delayMicroseconds(10);

  ads_spi_transfer(0x40 | ((reg & 0x03) << 2));
  ads_spi_transfer(val);

  delayMicroseconds(10);
  digitalWrite(PIN_ADS_CS, HIGH);
  delayMicroseconds(10);
}

static uint8_t ads_read_reg(uint8_t reg) {
  digitalWrite(PIN_ADS_CS, LOW);
  delayMicroseconds(10);

  ads_spi_transfer(0x20 | ((reg & 0x03) << 2));

  uint8_t val = ads_spi_transfer(0x00);

  delayMicroseconds(10);
  digitalWrite(PIN_ADS_CS, HIGH);
  delayMicroseconds(10);

  return val;
}

// ============================================================================
// PT100 RESISTANCE TO TEMPERATURE
// ============================================================================

static float pt100ResistanceToTemperature(float resistance) {
  if (!isfinite(resistance) ||
      resistance < 18.0f ||
      resistance > 400.0f) {
    return -999.0f;
  }

  float temperature = (resistance - PT100_R0) / 0.385f;

  for (int i = 0; i < 15; i++) {
    float t2 = temperature * temperature;
    float t3 = t2 * temperature;

    float calculatedResistance;
    float derivative;

    if (temperature >= 0.0f) {
      calculatedResistance =
          PT100_R0 *
          (1.0f + PT100_A * temperature + PT100_B * t2);

      derivative =
          PT100_R0 *
          (PT100_A + 2.0f * PT100_B * temperature);
    } else {
      calculatedResistance =
          PT100_R0 *
          (1.0f + PT100_A * temperature +
           PT100_B * t2 +
           PT100_C * (temperature - 100.0f) * t3);

      derivative =
          PT100_R0 *
          (PT100_A + 2.0f * PT100_B * temperature +
           PT100_C * (4.0f * t3 - 300.0f * t2));
    }

    if (!isfinite(derivative) ||
        fabsf(derivative) < 1e-9f) {
      return -999.0f;
    }

    float correction =
        (calculatedResistance - resistance) / derivative;

    temperature -= correction;

    if (fabsf(correction) < 0.0001f) break;
  }

  if (!isfinite(temperature) ||
      temperature < -200.0f ||
      temperature > 850.0f) {
    return -999.0f;
  }

  return temperature;
}

// ============================================================================
// ADS1220 RAW ACQUISITION
// ============================================================================

static int32_t readADS1220Raw() {
  ads_send_cmd(0x08);
  delay(60);

  digitalWrite(PIN_ADS_CS, LOW);
  delayMicroseconds(10);

  ads_spi_transfer(0x10);

  uint8_t b0 = ads_spi_transfer(0x00);
  uint8_t b1 = ads_spi_transfer(0x00);
  uint8_t b2 = ads_spi_transfer(0x00);

  digitalWrite(PIN_ADS_CS, HIGH);
  delayMicroseconds(10);

  int32_t raw =
      ((int32_t)b0 << 16) |
      ((int32_t)b1 << 8) |
      (int32_t)b2;

  if (raw & 0x800000) {
    raw |= 0xFF000000;
  }

  return raw;
}

// ============================================================================
// ADS1220 PT100 ACQUISITION AND CONVERSION
// ============================================================================

static float readExternalPT100() {
  if (!s_ads1220Detected) {
    Serial.println("{\"log\":\"[ADS] Not detected\"}");
    return -999.0f;
  }

  ads_write_reg(0x00, 0x66);
  ads_write_reg(0x01, 0x04);
  ads_write_reg(0x02, 0x55);
  ads_write_reg(0x03, 0x70);

  delay(2);

  int32_t raw = readADS1220Raw();

  uint8_t r0 = ads_read_reg(0x00);
  uint8_t r1 = ads_read_reg(0x01);
  uint8_t r2 = ads_read_reg(0x02);
  uint8_t r3 = ads_read_reg(0x03);

  if (raw <= 0 || raw >= 8388607) {
    Serial.print("{\"log\":\"[PT100] Invalid ADC RAW=");
    Serial.print(raw);
    Serial.println("\"}");
    return -999.0f;
  }

  const float denominator = 4194304.0f * ADS1220_GAIN;

  float rtdResistance =
      ((float)raw * PT100_RREF_OHMS) / denominator;

  float temperature =
      pt100ResistanceToTemperature(rtdResistance);

  Serial.print("{\"log\":\"[PT100] R0=0x");
  Serial.print(r0, HEX);
  Serial.print(" R1=0x");
  Serial.print(r1, HEX);
  Serial.print(" R2=0x");
  Serial.print(r2, HEX);
  Serial.print(" R3=0x");
  Serial.print(r3, HEX);
  Serial.print(" RAW=");
  Serial.print(raw);
  Serial.print(" RRTD=");
  Serial.print(rtdResistance, 4);
  Serial.print(" TEMP=");
  Serial.print(temperature, 2);
  Serial.println("\"}");

  return temperature;
}

// ============================================================================
// ADS1220 INTERNAL TEMPERATURE SENSOR
// ============================================================================

static float readADS1220InternalTemp() {
  if (!s_ads1220Detected) return -999.0f;

  ads_write_reg(0x01, 0x02);

  ads_send_cmd(0x08);
  delay(60);

  digitalWrite(PIN_ADS_CS, LOW);
  delayMicroseconds(10);

  ads_spi_transfer(0x10);

  uint8_t msb = ads_spi_transfer(0x00);
  uint8_t mid = ads_spi_transfer(0x00);

  ads_spi_transfer(0x00);

  digitalWrite(PIN_ADS_CS, HIGH);
  delayMicroseconds(10);

  ads_write_reg(0x01, 0x04);
  ads_send_cmd(0x08);

  int16_t raw14 =
      (int16_t)(((uint16_t)msb << 8) | mid) >> 2;

  if (raw14 & 0x2000) {
    raw14 |= 0xC000;
  }

  float tempInternal = (float)raw14 * 0.03125f;

  if (tempInternal >= -40.0f &&
      tempInternal <= 125.0f &&
      raw14 != 0 &&
      (raw14 & 0x3FFF) != 0x3FFF) {
    return tempInternal;
  }

  return -999.0f;
}

// ============================================================================
// HARDWARE IDENTITY DETECTION
// ============================================================================

static char g_uniqueId[28] = {0};
static char g_friendlyName[48] = {0};

const char *getUniqueBoardId() {
  if (g_uniqueId[0] != '\0') return g_uniqueId;

#if defined(ARDUINO_ARCH_NRF54L15CLEAN)

  uint64_t devId = xiao_nrf54l15::Ficr::deviceId();

  uint32_t high = (uint32_t)(devId >> 32);
  uint32_t low = (uint32_t)(devId & 0xFFFFFFFF);

  snprintf(g_uniqueId, sizeof(g_uniqueId),
           "xiao-%04x%04x",
           (unsigned int)(high & 0xFFFF),
           (unsigned int)(low & 0xFFFF));

#elif defined(ESP32)

  uint64_t chipid = ESP.getEfuseMac();

  uint16_t high = (uint16_t)(chipid >> 32);
  uint32_t low = (uint32_t)chipid;

  snprintf(g_uniqueId, sizeof(g_uniqueId),
           "xiao-%04x%04x",
           (unsigned int)(high & 0xFFFF),
           (unsigned int)(low & 0xFFFF));

#elif defined(ARDUINO_ARCH_RP2040)

  pico_unique_board_id_t pId;
  pico_get_unique_board_id(&pId);

  snprintf(g_uniqueId, sizeof(g_uniqueId),
           "xiao-%02x%02x%02x%02x",
           pId.id[4], pId.id[5], pId.id[6], pId.id[7]);

#elif defined(ARDUINO_ARCH_SAMD)

  volatile uint32_t *p = (volatile uint32_t *)0x0080A00C;

  snprintf(g_uniqueId, sizeof(g_uniqueId),
           "xiao-%04x",
           (unsigned int)(*p & 0xFFFF));

#else

  snprintf(g_uniqueId, sizeof(g_uniqueId),
           "xiao-%04x",
           (unsigned int)random(0x1000, 0xFFFF));

#endif

  return g_uniqueId;
}

const char *getBoardFriendlyName(const char *uniqueId) {
  if (g_friendlyName[0] != '\0') return g_friendlyName;

  const char *suffix = uniqueId;

  if (strncmp(suffix, "xiao-", 5) == 0) {
    suffix += 5;
  }

  char upperSuffix[24] = {0};
  size_t i = 0;

  for (; suffix[i] != '\0' &&
         i < sizeof(upperSuffix) - 1; i++) {
    char c = suffix[i];

    if (c >= 'a' && c <= 'z') c -= 32;

    upperSuffix[i] = c;
  }

  upperSuffix[i] = '\0';

  snprintf(g_friendlyName, sizeof(g_friendlyName),
           "Sensor Node (%s)", upperSuffix);

  return g_friendlyName;
}

// ============================================================================
// BATTERY MONITORING - XIAO nRF54L15 CORE 1.0.22
// Diagnostic version
// ============================================================================

static int g_batteryRaw = -1;
static float g_batteryDividerVolts = -1.0f;
static float g_batteryVoltage = -1.0f;

static float readBatteryVoltage() {

  // Enable battery divider control.
  pinMode(VBAT_EN, OUTPUT);

  // Disable divider before measurement.
  digitalWrite(VBAT_EN, LOW);

  // Enable divider.
  digitalWrite(VBAT_EN, HIGH);

  // Allow voltage to settle.
  delay(5);

  // Read battery ADC.
  g_batteryRaw = analogRead(VBAT_READ);

  // Disable divider after reading.
  digitalWrite(VBAT_EN, LOW);

  // The official example uses a 10-bit ADC scale (0-1023).
  // Do not treat values outside that range as valid measurements.
  if (g_batteryRaw < 0 || g_batteryRaw > 1023) {
    g_batteryDividerVolts = -1.0f;
    g_batteryVoltage = -1.0f;
    return -1.0f;
  }

  // Official XIAO example voltage conversion.
  g_batteryDividerVolts =
      (3.6f * (float)g_batteryRaw) / 1023.0f;

  // Board divider ratio is 2:1.
  g_batteryVoltage = g_batteryDividerVolts * 2.0f;

  return g_batteryVoltage;
}

int readBatteryPercentage() {

  float voltage = readBatteryVoltage();

  int pct = -1;

  if (voltage >= 0.0f) {

    // Approximate mapping, not a calibrated fuel gauge.
    pct = (int)(
        ((voltage - 2.5f) / (3.3f - 2.5f)) * 100.0f
    );

    pct = constrain(pct, 0, 100);
  }

  // Battery diagnostic log.
  Serial.print("{\"log\":\"[BATTERY] RAW=");
  Serial.print(g_batteryRaw);

  if (voltage >= 0.0f) {

    Serial.print(" ADC=");
    Serial.print(g_batteryDividerVolts, 3);

    Serial.print("V VBAT=");
    Serial.print(g_batteryVoltage, 3);

    Serial.print("V PERCENT=");
    Serial.print(pct);

  } else {

    Serial.print(" ADC=INVALID VBAT=INVALID PERCENT=-1");
  }

  Serial.println("\"}");

  return pct;
}

// ============================================================================
// SENSOR FILTERING AND ACQUISITION
// ============================================================================

static float s_smoothTemp = 0.0f;
static bool s_tempInitialized = false;

static float s_gravX = 0.0f;
static float s_gravY = 0.0f;
static uint16_t s_gravSampleCount = 0;

void readAllSensors(float &vx,
                    float &vy,
                    float &ax,
                    float &ay,
                    int &rpm,
                    float &temp) {

  uint8_t raw[8] = {0};

  adxl_read_multi(ADXL38X_XDATA_H, raw, 8);

  int16_t rawX = (int16_t)((raw[0] << 8) | raw[1]);
  int16_t rawY = (int16_t)((raw[2] << 8) | raw[3]);

  // ADXL382 15g range: 2000 LSB/g -> m/s²
  float raw_ax = ((float)rawX / 2000.0f) * 9.80665f;
  float raw_ay = ((float)rawY / 2000.0f) * 9.80665f;

  // Adaptive Gravity Tracking:
  // Initial 5 samples lock the initial mounting orientation.
  // During regular runtime, adapt with alpha=0.08 to track physical tilting
  // without subtracting dynamic shock/vibration spikes.
  s_gravSampleCount++;

  if (s_gravSampleCount <= 5) {
    float alpha = 1.0f / (float)s_gravSampleCount;
    s_gravX = s_gravX * (1.0f - alpha) + raw_ax * alpha;
    s_gravY = s_gravY * (1.0f - alpha) + raw_ay * alpha;
  } else {
    // Fast adaptive tilt filter: prevents tilting from permanently offsetting AC vibration
    s_gravX = 0.92f * s_gravX + 0.08f * raw_ax;
    s_gravY = 0.92f * s_gravY + 0.08f * raw_ay;
  }

  // True dynamic physical acceleration
  float dynX = raw_ax - s_gravX;
  float dynY = raw_ay - s_gravY;

  ax = dynX;
  ay = dynY;

  // Vibration velocity approximation at 25 Hz shaft frequency (ISO 10816: v = |a| / (2*pi*f))
  const float twoPiF = 2.0f * 3.14159f * 25.0f;
  vx = fabsf(dynX) / twoPiF;
  vy = fabsf(dynY) / twoPiF;

  // Shaft RPM is disabled for now (will be addressed in a future milestone)
  rpm = 0;

  // PT100 temperature acquisition (with ADS1220 internal fallback & EMA smoothing).
  float pt100 = readExternalPT100();

  if (pt100 >= -50.0f && pt100 <= 200.0f) {
    if (!s_tempInitialized) {
      s_smoothTemp = pt100;
      s_tempInitialized = true;
    } else {
      s_smoothTemp = (TEMP_FILTER_ALPHA * pt100) + ((1.0f - TEMP_FILTER_ALPHA) * s_smoothTemp);
    }
    temp = s_smoothTemp;
  } else {
    // Secondary fallback: ADS1220 precision on-chip sensor
    float adsInternal = readADS1220InternalTemp();
    if (adsInternal >= -40.0f && adsInternal <= 125.0f) {
      if (!s_tempInitialized) {
        s_smoothTemp = adsInternal;
        s_tempInitialized = true;
      } else {
        s_smoothTemp = (TEMP_FILTER_ALPHA * adsInternal) + ((1.0f - TEMP_FILTER_ALPHA) * s_smoothTemp);
      }
      temp = s_smoothTemp;
    } else if (s_tempInitialized && s_smoothTemp > -100.0f) {
      // Retain last valid smoothed reading rather than zeroing out during transient spikes
      temp = s_smoothTemp;
    } else {
      temp = 25.0f;
    }
  }
}

// ============================================================================
// TELEMETRY FORMATTING
// ============================================================================

static void formatFloat(char *dest,
                        size_t destSize,
                        float val,
                        int decimals) {

  bool neg = (val < 0.0f);

  if (neg) val = -val;

  int intPart = (int)val;
  float diff = val - (float)intPart;

  int multiplier = 1;

  for (int i = 0; i < decimals; i++) {
    multiplier *= 10;
  }

  int fracPart = (int)(diff * multiplier + 0.5f);

  if (fracPart >= multiplier) {
    intPart++;
    fracPart = 0;
  }

  if (neg) {
    snprintf(dest, destSize, "-%d.%0*d",
             intPart, decimals, fracPart);
  } else {
    snprintf(dest, destSize, "%d.%0*d",
             intPart, decimals, fracPart);
  }
}

static void emitTelemetryPayload(const char *assetId,
                                 const char *assetName,
                                 float vx,
                                 float vy,
                                 float ax,
                                 float ay,
                                 float temp,
                                 int rpm,
                                 int battery) {

  char strVx[12];
  char strVy[12];
  char strAx[12];
  char strAy[12];
  char strTemp[12];

  formatFloat(strVx, sizeof(strVx), vx, 4);
  formatFloat(strVy, sizeof(strVy), vy, 4);
  formatFloat(strAx, sizeof(strAx), ax, 4);
  formatFloat(strAy, sizeof(strAy), ay, 4);
  formatFloat(strTemp, sizeof(strTemp), temp, 1);

  char buf[192];

  int n = snprintf(
      buf,
      sizeof(buf),
      "{\"id\":\"%s\",\"name\":\"%s\",\"vx\":%s,\"vy\":%s,"
      "\"ax\":%s,\"ay\":%s,\"t\":%s,\"rpm\":%d,\"bat\":%d,\"rate\":%lu}\n",
      assetId,
      assetName,
      strVx,
      strVy,
      strAx,
      strAy,
      strTemp,
      rpm,
      battery,
      (unsigned long)s_samplingRateHz
  );

  if (n <= 0 || n >= (int)sizeof(buf)) return;

  // USB Serial telemetry.
  if (Serial) {
    Serial.write((const uint8_t *)buf, (size_t)n);
  }

  // BLE Nordic UART Service telemetry.
#if HAS_BLE
  if (Bluefruit.connected() && bleuart.notifyEnabled()) {
    bleuart.write((const uint8_t *)buf, (size_t)n);
    bleuart.flushTXD();
  }
#endif
}

// ============================================================================
// ASSET IDENTITY
// ============================================================================

static const char *g_effectiveAssetId = ASSET_ID;
static const char *g_effectiveAssetName = ASSET_NAME;

// ============================================================================
// BLE CALLBACKS
// ============================================================================

#if HAS_BLE

static bool s_linkReportPending = false;
static unsigned long s_linkConnectMs = 0;

void connectCallback(uint16_t conn_handle) {
  BLEConnection *conn = Bluefruit.Connection(conn_handle);
  if (conn) {
    conn->requestMtuExchange(247);
    conn->requestDataLengthUpdate();
    conn->requestPHY(BLE_GAP_PHY_2MBPS);
  }
  s_linkReportPending = true;
  s_linkConnectMs = millis();
  if (Serial) {
    Serial.println("{\"log\":\"[BLE] Central connected, negotiating MTU/DLE/PHY...\"}");
  }
}

void disconnectCallback(uint16_t conn_handle, uint8_t reason) {
  if (Serial) {
    Serial.print("{\"log\":\"[BLE] Central disconnected, reason=0x");
    Serial.print(reason, HEX);
    Serial.println("\"}");
  }
}

#endif

// ============================================================================
// SETUP
// ============================================================================

void setup() {

  Serial.begin(BAUD_RATE);

  // 1. Power sensor rails.
  pinMode(PIN_LOAD_SWITCH, OUTPUT);
  digitalWrite(PIN_LOAD_SWITCH, HIGH);

  delay(150);

  // 2. Configure shared SPI pins.
  pinMode(PIN_ADXL_CS, OUTPUT);
  digitalWrite(PIN_ADXL_CS, HIGH);

  pinMode(PIN_ADS_CS, OUTPUT);
  digitalWrite(PIN_ADS_CS, HIGH);

  pinMode(PIN_ADXL_SCK, OUTPUT);
  digitalWrite(PIN_ADXL_SCK, LOW);

  pinMode(PIN_ADXL_MOSI, OUTPUT);
  digitalWrite(PIN_ADXL_MOSI, LOW);

  pinMode(PIN_PSRAM_CS, OUTPUT); digitalWrite(PIN_PSRAM_CS, HIGH);
  pinMode(PIN_PSRAM_SCK, OUTPUT); digitalWrite(PIN_PSRAM_SCK, LOW);
  pinMode(PIN_PSRAM_MOSI, OUTPUT); digitalWrite(PIN_PSRAM_MOSI, LOW);
  pinMode(PIN_PSRAM_MISO, INPUT);

  SPI.setPins(PIN_ADXL_SCK, PIN_ADXL_MISO, PIN_ADXL_MOSI, PIN_ADXL_CS);
  SPI.begin();

  pinMode(PIN_ADXL_MISO, INPUT);

  // 3. Reset and configure ADXL382.
  adxl_write_reg(ADXL38X_REG_RESET, 0x52);
  delay(20);

  adxl_write_reg(ADXL38X_OP_MODE, 0x00);
  delay(5);

  adxl_write_reg(ADXL38X_DIG_EN, 0xF0);
  delay(5);

#if USE_HW_SPI
  SPI.setPins(0, 2, 1, PIN_ADXL_CS);
  SPI.begin();
#endif
  adxl_write_reg(ADXL38X_OP_MODE, 0x0C);
  delay(200);

  adxl_set_odr(8000);
  uint8_t devid_ad = adxl_read_reg(ADXL38X_DEVID_AD);
  uint8_t devid_mst = adxl_read_reg(ADXL38X_DEVID_MST);
  uint8_t part_id = adxl_read_reg(ADXL38X_PART_ID);
  s_adxl382Detected = (devid_ad == 0xAD && devid_mst == 0x1D);
  snprintf(s_adxlDevidLog, sizeof(s_adxlDevidLog),
           "{\"log\":\"ADXL DEVID=0x%02X MST=0x%02X PART=0x%02X %s\"}\n",
           devid_ad, devid_mst, part_id, s_adxl382Detected ? "OK" : "FAIL");

  // 4. Reset and configure ADS1220.
#if USE_HW_SPI
  SPI.end();
#endif
  ads_send_cmd(0x06);
  delay(15);

  ads_write_reg(0x00, 0x66);
  delay(2);

  ads_write_reg(0x01, 0x04);
  delay(2);

  ads_write_reg(0x02, 0x55);
  delay(2);

  ads_write_reg(0x03, 0x70);
  delay(2);

  ads_send_cmd(0x08);

  s_ads1220Detected = true;

  // 5. Resolve hardware identity.
  if (strcmp(g_effectiveAssetId, "auto") == 0 ||
      strlen(g_effectiveAssetId) == 0) {

    g_effectiveAssetId = getUniqueBoardId();
  }

  if (strcmp(g_effectiveAssetName, "auto") == 0 ||
      strlen(g_effectiveAssetName) == 0) {

    g_effectiveAssetName =
        getBoardFriendlyName(g_effectiveAssetId);
  }

  // 6. Initialize BLE.
#if HAS_BLE

  Bluefruit.configPrphConn(247, 6, 4, 4);
  Bluefruit.configPrphBandwidth(BANDWIDTH_MAX);
  Bluefruit.begin();

  char bleAdvName[32];

  snprintf(bleAdvName, sizeof(bleAdvName),
           "IAA-%s", g_effectiveAssetId);

  Bluefruit.setName(bleAdvName);
  Bluefruit.setTxPower(4);

  Bluefruit.Periph.setConnectCallback(connectCallback);
  Bluefruit.Periph.setDisconnectCallback(disconnectCallback);

  Bluefruit.Periph.setConnIntervalMS(15, 15);
  Bluefruit.Periph.setConnSlaveLatency(0);
  Bluefruit.Periph.setConnSupervisionTimeoutMS(4000);

  bleuart.begin();

  Bluefruit.Advertising.clearData();
  Bluefruit.ScanResponse.clearData();

  Bluefruit.Advertising.addFlags(
      BLE_GAP_ADV_FLAGS_LE_ONLY_GENERAL_DISC_MODE);

  Bluefruit.Advertising.addService(bleuart);
  Bluefruit.Advertising.addName();

  Bluefruit.ScanResponse.addName();

  Bluefruit.Advertising.restartOnDisconnect(true);
  Bluefruit.Advertising.setInterval(32, 244);
  Bluefruit.Advertising.start(0);

#endif

  // 7. Startup message.
  if (Serial) {

    Serial.print("{\"log\":\"[XIAO] Online as ");
    Serial.print(g_effectiveAssetName);

    Serial.print(" (ID: ");
    Serial.print(g_effectiveAssetId);

    Serial.println(
        "). Starting continuous live telemetry...\""
    );
  }
}

// ============================================================================
// DYNAMIC COMMAND PARSER (BLE & SERIAL)
// Allows changing sampling rate (1-15000 Hz) and duty cycle on the fly!
// ============================================================================

// ============================================================================
// GATE 2: RING BUFFER, FFT (N=1024), AND FRAMED RAW BURST TRANSFER
// ============================================================================
static void psram_cs(bool low) { digitalWrite(PIN_PSRAM_CS, low ? LOW : HIGH); }
static uint8_t psram_xfer(uint8_t b) {
  uint8_t r = 0;
  for (int i = 7; i >= 0; --i) {
    digitalWrite(PIN_PSRAM_MOSI, (b >> i) & 1);
    digitalWrite(PIN_PSRAM_SCK, HIGH);
    r = (r << 1) | (digitalRead(PIN_PSRAM_MISO) ? 1 : 0);
    digitalWrite(PIN_PSRAM_SCK, LOW);
  }
  return r;
}
static void psram_write(uint32_t addr, const uint8_t *buf, size_t len) {
  psram_cs(true);
  psram_xfer(0x02);
  psram_xfer((addr >> 16) & 0xFF);
  psram_xfer((addr >> 8) & 0xFF);
  psram_xfer(addr & 0xFF);
  for (size_t i = 0; i < len; ++i) psram_xfer(buf[i]);
  psram_cs(false);
}
static void psram_read(uint32_t addr, uint8_t *buf, size_t len) {
  psram_cs(true);
  psram_xfer(0x03);
  psram_xfer((addr >> 16) & 0xFF);
  psram_xfer((addr >> 8) & 0xFF);
  psram_xfer(addr & 0xFF);
  for (size_t i = 0; i < len; ++i) buf[i] = psram_xfer(0x00);
  psram_cs(false);
}

#define PIN_PSRAM_CS   D7
#define PIN_PSRAM_SCK  D8
#define PIN_PSRAM_MISO D9
#define PIN_PSRAM_MOSI D10

static void psram_cs(bool low) { digitalWrite(PIN_PSRAM_CS, low ? LOW : HIGH); }
static uint8_t psram_xfer(uint8_t b) {
  uint8_t r = 0;
  for (int i = 7; i >= 0; --i) {
    digitalWrite(PIN_PSRAM_MOSI, (b >> i) & 1);
    digitalWrite(PIN_PSRAM_SCK, HIGH);
    r = (r << 1) | (digitalRead(PIN_PSRAM_MISO) ? 1 : 0);
    digitalWrite(PIN_PSRAM_SCK, LOW);
  }
  return r;
}
static void psram_write(uint32_t addr, const uint8_t *buf, size_t len) {
  psram_cs(true);
  psram_xfer(0x02);
  psram_xfer((addr >> 16) & 0xFF);
  psram_xfer((addr >> 8) & 0xFF);
  psram_xfer(addr & 0xFF);
  for (size_t i = 0; i < len; ++i) psram_xfer(buf[i]);
  psram_cs(false);
}
static void psram_read(uint32_t addr, uint8_t *buf, size_t len) {
  psram_cs(true);
  psram_xfer(0x03);
  psram_xfer((addr >> 16) & 0xFF);
  psram_xfer((addr >> 8) & 0xFF);
  psram_xfer(addr & 0xFF);
  for (size_t i = 0; i < len; ++i) buf[i] = psram_xfer(0x00);
  psram_cs(false);
}

#define GATE2_RING_CAP 4096U
#define GATE2_FFT_N 1024U
static uint32_t s_targetRateHz = 8000UL;
static int16_t s_ringX[GATE2_RING_CAP];
static int16_t s_ringY[GATE2_RING_CAP];
static int16_t s_ringZ[GATE2_RING_CAP];
static volatile uint32_t s_ringHead = 0;
static volatile uint32_t s_ringCount = 0;
static volatile uint32_t s_droppedSamples = 0;
static uint32_t s_measuredRateHz = 0;
static uint32_t s_lastFftUs = 0;
static uint16_t s_burstId = 0;

static float s_fftRe[GATE2_FFT_N];
static float s_fftIm[GATE2_FFT_N];

static uint32_t crc32_ieee(const uint8_t *data, size_t len) {
  uint32_t crc = 0xFFFFFFFFUL;
  for (size_t i = 0; i < len; ++i) {
    crc ^= data[i];
    for (int b = 0; b < 8; ++b) {
      crc = (crc & 1) ? ((crc >> 1) ^ 0xEDB88320UL) : (crc >> 1);
    }
  }
  return crc ^ 0xFFFFFFFFUL;
}

static void adxl_set_odr(uint16_t rateHz) {
  // Datasheet Table 16 & 67: transition through Standby (0x26 = 0x00), RANGE[7:6]=00 (+/-15g)
  adxl_write_reg(ADXL38X_OP_MODE, 0x00);
  delay(2);
  adxl_write_reg(ADXL38X_DIG_EN, 0x78);    // X, Y, Z + FIFO_EN (bit 3)
  adxl_write_reg(ADXL38X_FIFO_CFG0, 0x20); // FIFO_MODE = 0b10 (Stream)
  adxl_write_reg(ADXL38X_FIFO_CFG1, 48);   // Watermark = 48 words (16 XYZ samples)
  uint8_t opMode = 0x08; // 8 kHz (RBW)
  if (rateHz >= 16000) opMode = 0x0C;      // 16 kHz (HP)
  else if (rateHz <= 4000) opMode = 0x04;  // 4 kHz (LP)
  adxl_write_reg(ADXL38X_OP_MODE, opMode);
  delay(2); // Datasheet: 2 ms settle time after entering measurement mode
}

static volatile uint32_t s_fifoOverruns = 0;
static void gate2_read_fifo_block(uint32_t targetSamples, uint32_t startIdx) {
  uint32_t collected = 0;
  uint32_t tStart = micros();
  while (collected < targetSamples && (micros() - tStart) < 2000000UL) {
    uint8_t st0 = adxl_read_reg(ADXL38X_STATUS0);
    if (st0 & 0x04) s_fifoOverruns++; // FIFO_OVERRUN
    if (st0 & 0x08) { // FIFO_WATERMARK (16 XYZ samples = 96 bytes)
      uint8_t buf[96];
      adxl_read_multi(ADXL38X_FIFO_DATA, buf, 96);
      for (int k = 0; k < 16 && collected < targetSamples; ++k) {
        uint32_t idx = (startIdx + collected) % GATE2_RING_CAP;
        s_ringX[idx] = (int16_t)((buf[k * 6 + 0] << 8) | buf[k * 6 + 1]);
        s_ringY[idx] = (int16_t)((buf[k * 6 + 2] << 8) | buf[k * 6 + 3]);
        s_ringZ[idx] = (int16_t)((buf[k * 6 + 4] << 8) | buf[k * 6 + 5]);
        collected++;
      }
    }
  }
  s_ringHead = startIdx + collected;
  s_ringCount = (collected < GATE2_RING_CAP) ? collected : GATE2_RING_CAP;
}

static void gate2_sample_once() {
  uint8_t raw[6];
  adxl_read_multi(ADXL38X_XDATA_H, raw, 6);
  int16_t x = (int16_t)((raw[0] << 8) | raw[1]);
  int16_t y = (int16_t)((raw[2] << 8) | raw[3]);
  int16_t z = (int16_t)((raw[4] << 8) | raw[5]);
  uint32_t idx = s_ringHead % GATE2_RING_CAP;
  s_ringX[idx] = x;
  s_ringY[idx] = y;
  s_ringZ[idx] = z;
  s_ringHead++;
  if (s_ringCount < GATE2_RING_CAP) {
    s_ringCount++;
  } else {
    s_droppedSamples++;
  }
}

static uint32_t s_invalidWindows = 0;
static void gate2_compute_fft_1024(float *rmsOut, float *peakOut, char *axisOut, uint8_t *binsOut, size_t numBins) {
  uint32_t t0 = micros();
  const float two_pi = 6.28318530718f;
  const float scale_ms2 = 9.80665f / 2000.0f; // ADXL382 +/-15g: 2000 LSB/g
  uint32_t start = (s_ringHead >= GATE2_FFT_N) ? (s_ringHead - GATE2_FFT_N) : 0;

  double mx = 0, my = 0, mz = 0;
  for (uint32_t i = 0; i < GATE2_FFT_N; ++i) {
    uint32_t idx = (start + i) % GATE2_RING_CAP;
    mx += s_ringX[idx]; my += s_ringY[idx]; mz += s_ringZ[idx];
  }
  mx /= GATE2_FFT_N; my /= GATE2_FFT_N; mz /= GATE2_FFT_N;

  double sx = 0, sy = 0, sz = 0;
  for (uint32_t i = 0; i < GATE2_FFT_N; ++i) {
    uint32_t idx = (start + i) % GATE2_RING_CAP;
    double dx = (s_ringX[idx] - mx) * scale_ms2;
    double dy = (s_ringY[idx] - my) * scale_ms2;
    double dz = (s_ringZ[idx] - mz) * scale_ms2;
    sx += dx * dx; sy += dy * dy; sz += dz * dz;
  }
  const int16_t *bestRing = s_ringZ;
  double bestMean = mz;
  double bestSumSq = sz;
  *axisOut = 'Z';
  if (sx >= sy && sx >= sz) { bestRing = s_ringX; bestMean = mx; bestSumSq = sx; *axisOut = 'X'; }
  else if (sy >= sx && sy >= sz) { bestRing = s_ringY; bestMean = my; bestSumSq = sy; *axisOut = 'Y'; }

  static bool s_loggedStartSamples = false;
  if (!s_loggedStartSamples && bleuart.notifyEnabled()) {
    s_loggedStartSamples = true;
    char logBuf[256];
    int p = snprintf(logBuf, sizeof(logBuf),
                     "{\"log\":\"ADXL mean_ms2=[%.2f,%.2f,%.2f] raw0_7=[",
                     (float)(mx * scale_ms2), (float)(my * scale_ms2), (float)(mz * scale_ms2));
    for (int i = 0; i < 8 && p < (int)sizeof(logBuf) - 16; ++i) {
      uint32_t idx = (start + i) % GATE2_RING_CAP;
      p += snprintf(logBuf + p, sizeof(logBuf) - p, "%s%d", (i ? "," : ""), (int)s_ringZ[idx]);
    }
    snprintf(logBuf + p, sizeof(logBuf) - p, "]\"}\n");
    bleuart.print(logBuf);
  }

  float maxAbs = 0.0f;
  for (uint32_t i = 0; i < GATE2_FFT_N; ++i) {
    uint32_t idx = (start + i) % GATE2_RING_CAP;
    float ac = (float)((bestRing[idx] - bestMean) * scale_ms2);
    if (fabsf(ac) > maxAbs) maxAbs = fabsf(ac);
    float w = 0.5f * (1.0f - cosf(two_pi * i / (GATE2_FFT_N - 1)));
    s_fftRe[i] = ac * w;
    s_fftIm[i] = 0.0f;
  }
  *rmsOut = sqrtf((float)(bestSumSq / GATE2_FFT_N));
  *peakOut = maxAbs;

  uint32_t j = 0;
  for (uint32_t i = 0; i < GATE2_FFT_N; ++i) {
    if (i < j) {
      float tr = s_fftRe[i]; s_fftRe[i] = s_fftRe[j]; s_fftRe[j] = tr;
      float ti = s_fftIm[i]; s_fftIm[i] = s_fftIm[j]; s_fftIm[j] = ti;
    }
    uint32_t m = GATE2_FFT_N >> 1;
    while (m >= 1 && j >= m) { j -= m; m >>= 1; }
    j += m;
  }
  for (uint32_t len = 2; len <= GATE2_FFT_N; len <<= 1) {
    float ang = -two_pi / len;
    float wlen_re = cosf(ang), wlen_im = sinf(ang);
    for (uint32_t i = 0; i < GATE2_FFT_N; i += len) {
      float w_re = 1.0f, w_im = 0.0f;
      uint32_t half = len >> 1;
      for (uint32_t k = 0; k < half; ++k) {
        float u_re = s_fftRe[i + k], u_im = s_fftIm[i + k];
        float v_re = s_fftRe[i + k + half] * w_re - s_fftIm[i + k + half] * w_im;
        float v_im = s_fftRe[i + k + half] * w_im + s_fftIm[i + k + half] * w_re;
        s_fftRe[i + k] = u_re + v_re; s_fftIm[i + k] = u_im + v_im;
        s_fftRe[i + k + half] = u_re - v_re; s_fftIm[i + k + half] = u_im - v_im;
        float nr = w_re * wlen_re - w_im * wlen_im;
        w_im = w_re * wlen_im + w_im * wlen_re;
        w_re = nr;
      }
    }
  }
  const float scale = 4.0f / GATE2_FFT_N;
  for (size_t b = 0; b < numBins && b < GATE2_FFT_N / 2; ++b) {
    float mag = sqrtf(s_fftRe[b] * s_fftRe[b] + s_fftIm[b] * s_fftIm[b]) * scale;
    float db = 20.0f * log10f((mag > 1e-4f ? mag : 1e-4f) / 10.0f); // 0 dB = 10 m/s^2, floor = -60 dB
    if (db < -60.0f) db = -60.0f;
    if (db > 0.0f) db = 0.0f;
    binsOut[b] = (uint8_t)((db + 60.0f) * (255.0f / 60.0f));
  }
  s_lastFftUs = micros() - t0;
}

static void send_raw_packet(uint16_t burstId, uint16_t seq, uint16_t totalSeqs, uint32_t startIdx, uint16_t count, uint32_t dropped) {
  uint8_t pkt[220];
  pkt[0] = 0xAA; pkt[1] = 0x55; pkt[2] = 0x49; pkt[3] = 0x41; // Magic: AA 55 I A
  pkt[4] = 1; // type=1 (raw burst)
  uint8_t payLen = (uint8_t)(count * 6);
  pkt[5] = payLen;
  memcpy(&pkt[6], &burstId, 2);
  memcpy(&pkt[8], &seq, 2);
  memcpy(&pkt[10], &totalSeqs, 2);
  uint16_t rate16 = (uint16_t)s_targetRateHz;
  memcpy(&pkt[12], &rate16, 2);
  uint16_t scale16 = 2000;
  memcpy(&pkt[14], &scale16, 2);
  memcpy(&pkt[16], &dropped, 4);
  for (uint16_t i = 0; i < count; ++i) {
    uint32_t idx = (startIdx + i) % GATE2_RING_CAP;
    memcpy(&pkt[20 + i * 6], &s_ringX[idx], 2);
    memcpy(&pkt[22 + i * 6], &s_ringY[idx], 2);
    memcpy(&pkt[24 + i * 6], &s_ringZ[idx], 2);
  }
  uint32_t crc = crc32_ieee(pkt, 20 + payLen);
  memcpy(&pkt[20 + payLen], &crc, 4);
  size_t totalLen = 24 + payLen;
  size_t cursor = 0;
  while (cursor < totalLen && Bluefruit.connected() && bleuart.notifyEnabled()) {
    size_t w = bleuart.write(&pkt[cursor], totalLen - cursor);
    if (w == 0) break;
    cursor += w;
  }
}

static bool s_tputTestActive = false;
static unsigned long s_tputStartMs = 0;
static uint32_t s_tputSeq = 0;
static uint32_t s_tputBytesAccepted = 0;
static uint32_t s_tputBytesAttempted = 0;
static uint32_t s_tputZeroWrites = 0;
static uint16_t s_tputCursor = 0;
static uint16_t s_tputFrameSize = 240;
static uint8_t s_tputPkt[244];

static void processIncomingCommand(const char *cmdStr) {
  if (!cmdStr || strlen(cmdStr) < 3) return;

  // Look for sampling_rate or rate
  const char *rateKey = strstr(cmdStr, "\"rate\":");
  if (!rateKey) rateKey = strstr(cmdStr, "\"sampling_rate\":");
  if (rateKey) {
    long r = atol(rateKey + (strstr(rateKey, ":") - rateKey + 1));
    if (r >= 1 && r <= 16000) {
      s_samplingRateHz = (uint32_t)r;
      if (r >= 1000) {
        s_targetRateHz = (uint32_t)r;
        adxl_set_odr((uint16_t)s_targetRateHz);
      }
      if (s_samplingRateHz <= 10) {
        s_sampleIntervalMs = 1000UL / s_samplingRateHz;
      } else if (s_samplingRateHz <= 50) {
        s_sampleIntervalMs = 100UL;
      } else {
        s_sampleIntervalMs = 500UL; // Telemetry summary update rate for high-frequency vibration
      }
      if (Serial) {
        Serial.print("{\"log\":\"[CONFIG] Dynamic sampling rate applied: ");
        Serial.print(s_samplingRateHz);
        Serial.println(" Hz\"}");
      }
    }
  }

  // Look for duty cycle or schedule
  if (strstr(cmdStr, "30s_10s") || strstr(cmdStr, "every_30s")) {
    s_dutyCycleMode = 3;
    s_burstActiveDurationMs = 10000UL;
    s_burstCyclePeriodMs = 30000UL;
  } else if (strstr(cmdStr, "steady") || strstr(cmdStr, "bench")) {
    s_dutyCycleMode = 1;
    s_burstActiveDurationMs = 10000UL;
    s_burstCyclePeriodMs = 13000UL;
  } else if (strstr(cmdStr, "field") || strstr(cmdStr, "battery")) {
    s_dutyCycleMode = 2;
    s_burstActiveDurationMs = 10000UL;
    s_burstCyclePeriodMs = 300000UL;
  } else if (strstr(cmdStr, "continuous")) {
    s_dutyCycleMode = 0;
  }

  if (strstr(cmdStr, "RESEND ")) {
    uint16_t reqBurst = 0, reqSeq = 0;
    if (sscanf(cmdStr, "RESEND %hu %hu", &reqBurst, &reqSeq) == 2 && reqBurst == s_burstId) {
      uint32_t burstSamples = (s_targetRateHz * 10UL < GATE2_RING_CAP) ? (s_targetRateHz * 10UL) : GATE2_RING_CAP;
      uint16_t totalSeqs = (uint16_t)((burstSamples + 31U) / 32U);
      if (reqSeq < totalSeqs) {
        uint32_t off = (uint32_t)reqSeq * 32UL;
        uint16_t cnt = (uint16_t)((burstSamples - off > 32UL) ? 32UL : (burstSamples - off));
        send_raw_packet(s_burstId, reqSeq, totalSeqs, off, cnt, s_droppedSamples);
      }
    }
    return;
  }

  // Look for throughput test mode
  if (strstr(cmdStr, "THROUGHPUT_TEST")) {
#if HAS_BLE
    if (Bluefruit.connected() && bleuart.notifyEnabled()) {
      bleuart.println("{\"log\":\"FW v1-tput START\"}");
      s_tputTestActive = true;
      s_tputStartMs = millis();
      s_tputSeq = 0;
      s_tputBytesAccepted = 0;
      s_tputBytesAttempted = 0;
      s_tputZeroWrites = 0;
      s_tputCursor = 0;
      int reqSize = 240;
      const char *sp = strchr(cmdStr, ' ');
      if (sp) reqSize = atoi(sp + 1);
      if (reqSize < 8) reqSize = 8;
      if (reqSize > 244) reqSize = 244;
      s_tputFrameSize = (uint16_t)reqSize;
      s_tputPkt[0] = 'T'; s_tputPkt[1] = 'P'; s_tputPkt[2] = 'U'; s_tputPkt[3] = 'T';
      memcpy(&s_tputPkt[4], &s_tputSeq, 4);
      memset(&s_tputPkt[8], 0, s_tputFrameSize - 8);
    }
#endif
    return;
  }

  // Look for streaming activation/pause
  if (strstr(cmdStr, "\"streaming\":false") || strstr(cmdStr, "\"active\":false")) {
    s_isStreamingActive = false;
  } else if (strstr(cmdStr, "\"streaming\":true") || strstr(cmdStr, "\"active\":true")) {
    s_isStreamingActive = true;
  }
}

static char s_serialCmdBuf[128];
static uint8_t s_serialCmdIdx = 0;

static void checkSerialCommands() {
  while (Serial && Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      if (s_serialCmdIdx > 0) {
        s_serialCmdBuf[s_serialCmdIdx] = '\0';
        processIncomingCommand(s_serialCmdBuf);
        s_serialCmdIdx = 0;
      }
    } else if (s_serialCmdIdx < sizeof(s_serialCmdBuf) - 1) {
      s_serialCmdBuf[s_serialCmdIdx++] = c;
    }
  }
}

#if HAS_BLE
static char s_bleCmdBuf[128];
static uint8_t s_bleCmdIdx = 0;

static void checkBleCommands() {
  while (bleuart.available()) {
    char c = (char)bleuart.read();
    if (c == '\n' || c == '\r') {
      if (s_bleCmdIdx > 0) {
        s_bleCmdBuf[s_bleCmdIdx] = '\0';
        processIncomingCommand(s_bleCmdBuf);
        s_bleCmdIdx = 0;
      }
    } else if (s_bleCmdIdx < sizeof(s_bleCmdBuf) - 1) {
      s_bleCmdBuf[s_bleCmdIdx++] = c;
    }
  }
}
#endif

// ============================================================================
// MAIN LOOP
// ============================================================================

static unsigned long lastSampleTime = 0;

void loop() {

  // Process any incoming dynamic config commands
  checkSerialCommands();
#if HAS_BLE
  checkBleCommands();
#endif

  unsigned long now = millis();

#if HAS_BLE
  if (s_linkReportPending && Bluefruit.connected() && (now - s_linkConnectMs >= 2000UL)) {
    s_linkReportPending = false;
    BLEConnection *conn = Bluefruit.Connection(0);
    uint16_t mtu = conn ? conn->getMtu() : 23;
    uint16_t interval_ms = conn ? (uint16_t)((conn->getConnectionInterval() * 125UL) / 100UL) : 0;
    uint8_t phy = conn ? conn->getPHY() : 0;
    uint16_t dle = conn ? conn->getDataLength() : 0;
    char msg[128];
    snprintf(msg, sizeof(msg), "{\"log\":\"FW v1-tput mtu=%u interval_ms=%u phy=%u dle=%u\"}\n",
             (unsigned)mtu, (unsigned)interval_ms, (unsigned)phy, (unsigned)dle);
    if (Serial) Serial.print(msg);
    if (bleuart.notifyEnabled()) bleuart.print(msg);
  }

  if (s_tputTestActive) {
    if (now - s_tputStartMs >= 60000UL || !Bluefruit.connected()) {
      s_tputTestActive = false;
      if (Bluefruit.connected() && bleuart.notifyEnabled()) {
        char summary[128];
        snprintf(summary, sizeof(summary),
                 "{\"log\":\"TPUT_DONE size=%u seq=%lu accepted=%lu attempted=%lu zero_writes=%lu\"}\n",
                 (unsigned)s_tputFrameSize, (unsigned long)s_tputSeq,
                 (unsigned long)s_tputBytesAccepted, (unsigned long)s_tputBytesAttempted,
                 (unsigned long)s_tputZeroWrites);
        bleuart.print(summary);
      }
    } else if (bleuart.notifyEnabled()) {
      size_t remaining = s_tputFrameSize - s_tputCursor;
      s_tputBytesAttempted += remaining;
      size_t w = bleuart.write(&s_tputPkt[s_tputCursor], remaining);
      if (w == 0) {
        s_tputZeroWrites++;
      } else {
        s_tputBytesAccepted += w;
        s_tputCursor += w;
        if (s_tputCursor >= s_tputFrameSize) {
          s_tputSeq++;
          s_tputCursor = 0;
          memcpy(&s_tputPkt[4], &s_tputSeq, 4);
          memset(&s_tputPkt[8], (uint8_t)(s_tputSeq & 0xFF), s_tputFrameSize - 8);
        }
      }
    }
    return;
  }
#endif

  // Handle duty cycle schedule
  bool inActiveWindow = true;
  if (s_dutyCycleMode > 0) {
    if (s_cycleStartTime == 0) s_cycleStartTime = now;
    unsigned long elapsed = now - s_cycleStartTime;
    if (elapsed >= s_burstCyclePeriodMs) {
      s_cycleStartTime = now;
      elapsed = 0;
    }
    inActiveWindow = (elapsed < s_burstActiveDurationMs);
  }

  if (s_isStreamingActive && inActiveWindow && !s_tputTestActive && s_adxl382Detected) {
    static uint32_t s_lastWinMs = 0;
    static uint32_t s_lastBurstMs = 0;
    uint32_t periodUs = 1000000UL / s_targetRateHz;

    if (now - s_lastBurstMs >= 30000UL && bleuart.notifyEnabled()) {
      s_lastBurstMs = now;
      s_burstId++;
      uint32_t burstSamples = (s_targetRateHz * 10UL < GATE2_RING_CAP) ? (s_targetRateHz * 10UL) : GATE2_RING_CAP;
      s_ringHead = 0;
      s_ringCount = 0;
      uint32_t nextUs = micros();
      for (uint32_t i = 0; i < burstSamples; ++i) {
        while ((int32_t)(micros() - nextUs) < 0) {}
        nextUs += periodUs;
        gate2_sample_once();
      }
      uint16_t totalSeqs = (uint16_t)((burstSamples + 31U) / 32U);
      for (uint16_t seq = 0; seq < totalSeqs && Bluefruit.connected() && bleuart.notifyEnabled(); ++seq) {
        uint32_t off = (uint32_t)seq * 32UL;
        uint16_t cnt = (uint16_t)((burstSamples - off > 32UL) ? 32UL : (burstSamples - off));
        send_raw_packet(s_burstId, seq, totalSeqs, off, cnt, s_droppedSamples);
      }
    } else if (now - s_lastWinMs >= 1000UL) {
      s_lastWinMs = now;
      uint32_t winStartUs = micros();
      uint32_t nextUs = winStartUs;
      for (uint32_t i = 0; i < GATE2_FFT_N; ++i) {
        while ((int32_t)(micros() - nextUs) < 0) {}
        nextUs += periodUs;
        gate2_sample_once();
      }
      uint32_t winUs = micros() - winStartUs;
      uint32_t expectedWinUs = GATE2_FFT_N * periodUs;
      if (winUs < (expectedWinUs * 90UL) / 100UL || winUs > (expectedWinUs * 110UL) / 100UL) {
        s_invalidWindows++;
      } else if (bleuart.notifyEnabled()) {
        static bool s_loggedRaw8 = false;
        if (!s_loggedRaw8) {
          s_loggedRaw8 = true;
          uint8_t devid = adxl_read_reg(ADXL38X_DEVID_AD);
          uint8_t mst = adxl_read_reg(ADXL38X_DEVID_MST);
          uint8_t partid = adxl_read_reg(ADXL38X_PART_ID);
          char idMsg[96];
          snprintf(idMsg, sizeof(idMsg), "{\"log\":\"ADXL DEVID=0x%02X MST=0x%02X PART=0x%02X %s\"}\n",
                   devid, mst, partid, (devid == 0xAD && mst == 0x1D) ? "OK" : "FAIL");
          bleuart.print(idMsg);

          double mx = 0, my = 0, mz = 0;
          for (uint32_t i = 0; i < GATE2_FFT_N; ++i) {
            mx += s_ringX[i]; my += s_ringY[i]; mz += s_ringZ[i];
          }
          const float sc = 9.80665f / 2000.0f;
          char rMsg[192];
          snprintf(rMsg, sizeof(rMsg),
                   "{\"log\":\"RAW8 z=[%d,%d,%d,%d,%d,%d,%d,%d] mean=(%.2f,%.2f,%.2f) m/s2\"}\n",
                   s_ringZ[0], s_ringZ[1], s_ringZ[2], s_ringZ[3],
                   s_ringZ[4], s_ringZ[5], s_ringZ[6], s_ringZ[7],
                   (float)(mx / GATE2_FFT_N) * sc, (float)(my / GATE2_FFT_N) * sc, (float)(mz / GATE2_FFT_N) * sc);
          bleuart.print(rMsg);
        }
        s_measuredRateHz = (uint32_t)((1024.0f * 1000000.0f) / (float)winUs);
        float rms = 0.0f, peak = 0.0f;
        char axis = 'Z';
        uint8_t bins[64];
        gate2_compute_fft_1024(&rms, &peak, &axis, bins, 64);
        char specBuf[400];
        int pos = snprintf(specBuf, sizeof(specBuf),
                           "{\"meas_hz\":%lu,\"win_us\":%lu,\"fft_us\":%lu,\"invalid_win\":%lu,\"axis\":\"%c\",\"db_floor\":-60,\"db_ref\":10.0,\"rms\":%.3f,\"peak\":%.3f,\"bins\":[",
                           (unsigned long)s_measuredRateHz, (unsigned long)winUs,
                           (unsigned long)s_lastFftUs, (unsigned long)s_invalidWindows,
                           axis, rms, peak);
        for (int i = 0; i < 64 && pos < (int)sizeof(specBuf) - 8; ++i) {
          pos += snprintf(specBuf + pos, sizeof(specBuf) - pos, "%s%u", (i ? "," : ""), (unsigned)bins[i]);
        }
        snprintf(specBuf + pos, sizeof(specBuf) - pos, "]}\n");
        bleuart.print(specBuf);
      }
    }
  }

  if (s_isStreamingActive && inActiveWindow && (now - lastSampleTime >= s_sampleIntervalMs)) {

    lastSampleTime = now;

    float vx = 0.0f;
    float vy = 0.0f;

    float ax = 0.0f;
    float ay = 0.0f;

    float temp = -999.0f;

    int rpm = 0;

    // Read accelerometer and PT100.
    readAllSensors(vx, vy, ax, ay, rpm, temp);

    // Read battery and print diagnostic information.
    int battery = readBatteryPercentage();

    // Send telemetry to Serial and BLE.
    emitTelemetryPayload(
        g_effectiveAssetId,
        g_effectiveAssetName,
        vx,
        vy,
        ax,
        ay,
        temp,
        rpm,
        battery
    );
  }

  yield();
}
