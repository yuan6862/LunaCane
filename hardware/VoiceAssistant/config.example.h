#pragma once

#define LUNACANE_WIFI_SSID "YOUR_2G_WIFI_SSID"
#define LUNACANE_WIFI_PASSWORD "YOUR_WIFI_PASSWORD"
#define LUNACANE_VOICE_UPLOAD_URL "http://192.168.1.100:8000/upload_audio"
#define LUNACANE_VOICE_DOWNLOAD_URL "http://192.168.1.100:8000/get_audio/"

// Verify every pin against the assembled expansion board before flashing.
#define LUNACANE_BUTTON_PIN 13
#define LUNACANE_MIC_I2S_SCK 7
#define LUNACANE_MIC_I2S_WS 15
#define LUNACANE_MIC_I2S_SD 16
#define LUNACANE_SPK_I2S_BCK 5
#define LUNACANE_SPK_I2S_WS 6
#define LUNACANE_SPK_I2S_DO 4

// Calibrate from measured silence noise and clipping rate on the installed mic.
#define LUNACANE_MIC_PCM_SHIFT 14
