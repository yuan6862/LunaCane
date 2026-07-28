#pragma once

#define LUNACANE_WIFI_SSID "YOUR_2G_WIFI_SSID"
#define LUNACANE_WIFI_PASSWORD "YOUR_WIFI_PASSWORD"
#define LUNACANE_SENSOR_URL "http://192.168.1.100:8000/sensor"

// Verify these two pins against the assembled expansion board with continuity
// testing before collection. Do not infer SDA/SCL order from a photograph.
#define LUNACANE_IMU_SDA_PIN 1
#define LUNACANE_IMU_SCL_PIN 2
#define LUNACANE_IMU_I2C_ADDRESS BMI2_I2C_PRIM_ADDR

#define LUNACANE_DEVICE_ID "lunacane-01"
#define LUNACANE_HARDWARE_REV "LunaCane-HW-2026-07"
#define LUNACANE_FIRMWARE_VERSION "collect-2.0.0"
#define LUNACANE_IMU_ORIENTATION "fixed-main-pod"
#define LUNACANE_AXIS_MAP "X=forward,Y=left,Z=up"
