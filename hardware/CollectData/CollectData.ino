#include <Arduino.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <Wire.h>
#include <SparkFun_BMI270_Arduino_Library.h>
#include <esp_system.h>
#include "config.h"

// Sampling and uploading run in separate FreeRTOS tasks.  When the queue is full
// new samples are dropped so an in-flight batch remains intact and can be retried.
constexpr uint16_t SAMPLE_RATE_HZ = 50;
constexpr TickType_t SAMPLE_PERIOD_TICKS = pdMS_TO_TICKS(1000 / SAMPLE_RATE_HZ);
constexpr size_t QUEUE_CAPACITY = 250;  // five seconds at 50 Hz
constexpr size_t BATCH_SIZE = 20;
constexpr uint32_t WIFI_CONNECT_TIMEOUT_MS = 15000;
constexpr uint32_t HTTP_TIMEOUT_MS = 10000;

BMI270 imu;
SemaphoreHandle_t queueMutex;

struct Sample {
  uint32_t t;
  float ax, ay, az;
  float gx, gy, gz;
};

Sample sampleQueue[QUEUE_CAPACITY];
size_t queueHead = 0;
size_t queueCount = 0;
uint32_t droppedSamples = 0;
uint32_t readErrors = 0;
uint32_t maxSampleIntervalMs = 0;
uint32_t missedSamplePeriods = 0;
uint32_t batchSeq = 0;
String uploadSessionId;

bool connectWiFi(uint32_t timeoutMs = WIFI_CONNECT_TIMEOUT_MS) {
  if (WiFi.status() == WL_CONNECTED) return true;
  Serial.print("Connecting WiFi");
  WiFi.disconnect(false);
  WiFi.begin(LUNACANE_WIFI_SSID, LUNACANE_WIFI_PASSWORD);
  const uint32_t started = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - started < timeoutMs) {
    delay(250);
    Serial.print('.');
  }
  Serial.println();
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("WiFi connection timed out; samples will remain queued");
    return false;
  }
  Serial.print("WiFi connected, IP: ");
  Serial.println(WiFi.localIP());
  return true;
}

bool configureIMU() {
  // Fixed acquisition contract: 50 Hz, +/-4 g, +/-500 dps, filtered performance mode.
  bmi2_sens_config accel = {};
  accel.type = BMI2_ACCEL;
  if (imu.getConfig(&accel) != BMI2_OK) return false;
  accel.cfg.acc.odr = BMI2_ACC_ODR_50HZ;
  accel.cfg.acc.range = BMI2_ACC_RANGE_4G;
  accel.cfg.acc.bwp = BMI2_ACC_NORMAL_AVG4;
  accel.cfg.acc.filter_perf = BMI2_PERF_OPT_MODE;
  if (imu.setConfig(accel) != BMI2_OK) return false;

  bmi2_sens_config gyro = {};
  gyro.type = BMI2_GYRO;
  if (imu.getConfig(&gyro) != BMI2_OK) return false;
  gyro.cfg.gyr.odr = BMI2_GYR_ODR_50HZ;
  gyro.cfg.gyr.range = BMI2_GYR_RANGE_500;
  gyro.cfg.gyr.bwp = BMI2_GYR_NORMAL_MODE;
  gyro.cfg.gyr.filter_perf = BMI2_PERF_OPT_MODE;
  gyro.cfg.gyr.noise_perf = BMI2_POWER_OPT_MODE;
  return imu.setConfig(gyro) == BMI2_OK;
}

bool initIMU() {
  Wire.begin(LUNACANE_IMU_SDA_PIN, LUNACANE_IMU_SCL_PIN);
  if (imu.beginI2C(LUNACANE_IMU_I2C_ADDRESS, Wire) != BMI2_OK) return false;
  if (!configureIMU()) return false;
  Serial.printf("BMI270: address=0x%02X SDA=%d SCL=%d rate=50Hz accel=+/-4g gyro=+/-500dps\n",
                LUNACANE_IMU_I2C_ADDRESS, LUNACANE_IMU_SDA_PIN, LUNACANE_IMU_SCL_PIN);
  Serial.printf("Hardware=%s firmware=%s orientation=%s axis_map=%s\n",
                LUNACANE_HARDWARE_REV, LUNACANE_FIRMWARE_VERSION,
                LUNACANE_IMU_ORIENTATION, LUNACANE_AXIS_MAP);
  return true;
}

void enqueueSample(const Sample &sample) {
  xSemaphoreTake(queueMutex, portMAX_DELAY);
  if (queueCount == QUEUE_CAPACITY) {
    ++droppedSamples;  // Preserve queued/in-flight data; explicitly drop newest.
  } else {
    sampleQueue[(queueHead + queueCount) % QUEUE_CAPACITY] = sample;
    ++queueCount;
  }
  xSemaphoreGive(queueMutex);
}

size_t peekBatch(Sample *batch) {
  xSemaphoreTake(queueMutex, portMAX_DELAY);
  const size_t count = min(queueCount, BATCH_SIZE);
  for (size_t i = 0; i < count; ++i) batch[i] = sampleQueue[(queueHead + i) % QUEUE_CAPACITY];
  xSemaphoreGive(queueMutex);
  return count;
}

void discardAcknowledged(size_t count) {
  xSemaphoreTake(queueMutex, portMAX_DELAY);
  count = min(count, queueCount);
  queueHead = (queueHead + count) % QUEUE_CAPACITY;
  queueCount -= count;
  xSemaphoreGive(queueMutex);
}

bool responseAcknowledges(const String &response, size_t expected) {
  const String marker = "\"received\":";
  int pos = response.indexOf(marker);
  if (pos < 0) return false;
  pos += marker.length();
  return response.substring(pos).toInt() == static_cast<int>(expected);
}

bool uploadBatch(const Sample *batch, size_t count) {
  String json;
  json.reserve(350 * count);
  json = "{\"device_id\":\"" LUNACANE_DEVICE_ID "\",\"session_id\":\"";
  json += uploadSessionId;
  json += "\",\"batch_seq\":" + String(batchSeq);
  json += ",\"hardware_rev\":\"" LUNACANE_HARDWARE_REV "\",\"firmware_version\":\"" LUNACANE_FIRMWARE_VERSION "\"";
  json += ",\"imu_orientation\":\"" LUNACANE_IMU_ORIENTATION "\",\"axis_map\":\"" LUNACANE_AXIS_MAP "\"";
  json += ",\"sample_rate_hz\":50,\"accel_range_g\":4,\"gyro_range_dps\":500";
  json += ",\"imu_address\":" + String(LUNACANE_IMU_I2C_ADDRESS);
  json += ",\"dropped_samples\":" + String(droppedSamples) + ",\"missed_sample_periods\":" + String(missedSamplePeriods);
  json += ",\"max_sample_interval_ms\":" + String(maxSampleIntervalMs) + ",\"samples\":[";
  for (size_t i = 0; i < count; ++i) {
    if (i) json += ',';
    json += "{\"t\":" + String(batch[i].t) + ",\"ax\":" + String(batch[i].ax, 5);
    json += ",\"ay\":" + String(batch[i].ay, 5) + ",\"az\":" + String(batch[i].az, 5);
    json += ",\"gx\":" + String(batch[i].gx, 5) + ",\"gy\":" + String(batch[i].gy, 5);
    json += ",\"gz\":" + String(batch[i].gz, 5) + '}';
  }
  json += "]}";

  HTTPClient http;
  http.setTimeout(HTTP_TIMEOUT_MS);
  if (!http.begin(LUNACANE_SENSOR_URL)) return false;
  http.addHeader("Content-Type", "application/json");
  const int code = http.POST(json);
  const String response = code > 0 ? http.getString() : "";
  http.end();
  const bool ok = code >= 200 && code < 300 && responseAcknowledges(response, count);
  Serial.printf("batch=%lu count=%u HTTP=%d ack=%s queued=%u dropped=%lu\n",
                batchSeq, count, code, ok ? "yes" : "no", queueCount, droppedSamples);
  return ok;
}

void samplingTask(void *) {
  TickType_t wake = xTaskGetTickCount();
  uint32_t previous = millis();
  for (;;) {
    vTaskDelayUntil(&wake, SAMPLE_PERIOD_TICKS);
    const uint32_t now = millis();
    const uint32_t interval = now - previous;
    previous = now;
    maxSampleIntervalMs = max(maxSampleIntervalMs, interval);
    if (interval > 30) missedSamplePeriods += max(1UL, interval / 20 - 1);
    if (imu.getSensorData() == BMI2_OK) {
      enqueueSample({now, imu.data.accelX, imu.data.accelY, imu.data.accelZ,
                     imu.data.gyroX, imu.data.gyroY, imu.data.gyroZ});
    } else {
      ++readErrors;
    }
  }
}

void uploadTask(void *) {
  Sample batch[BATCH_SIZE];
  for (;;) {
    const size_t count = peekBatch(batch);
    if (count < BATCH_SIZE || !connectWiFi() || !uploadBatch(batch, count)) {
      vTaskDelay(pdMS_TO_TICKS(1000));
      continue;
    }
    discardAcknowledged(count);
    ++batchSeq;
  }
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.printf("Reset reason: %d\n", static_cast<int>(esp_reset_reason()));
  uploadSessionId = String(LUNACANE_DEVICE_ID) + "-" + String((uint32_t)ESP.getEfuseMac(), HEX) + "-" + String(esp_random(), HEX);
  Serial.printf("Upload session: %s\n", uploadSessionId.c_str());
  WiFi.setSleep(false);
  WiFi.setAutoReconnect(true);
  queueMutex = xSemaphoreCreateMutex();
  if (!queueMutex || !initIMU()) {
    Serial.println("Fatal initialization failure");
    while (true) delay(1000);
  }
  connectWiFi();
  xTaskCreatePinnedToCore(samplingTask, "imu-50hz", 4096, nullptr, 3, nullptr, 1);
  xTaskCreatePinnedToCore(uploadTask, "http-upload", 8192, nullptr, 1, nullptr, 0);
}

void loop() { delay(1000); }
