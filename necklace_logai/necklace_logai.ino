/*
 * log.ai necklace — WiFi firmware (Seeed XIAO ESP32-S3 Sense)
 * -----------------------------------------------------------
 * This is the firmware currently flashed on the collar.
 *
 * Every PHOTO_INTERVAL_MS the collar takes a JPEG photo and POSTs it to the
 * Railway backend (`/api/v1/uploads`) as multipart/form-data, field name "photo".
 * The server runs the AI food detection — the collar does no processing.
 *
 * SETUP: copy `secrets.example.h` to `secrets.h` (same folder) and fill in the
 * WiFi network the collar should join (usually a phone's Personal Hotspot —
 * must be 2.4 GHz) and the device key. `secrets.h` is gitignored.
 *
 * Alternative: `../necklace_logai_ble/` streams photos over Bluetooth LE to a
 * phone relay page instead of using WiFi (experimental, not in use).
 */

#include "esp_camera.h"
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include "secrets.h"  // defines WIFI_SSID, WIFI_PASSWORD, and DEVICE_KEY

const char* ssid = WIFI_SSID;
const char* password = WIFI_PASSWORD;
// TODO: replace with the real Railway host once it's known.
const char* serverUrl = "https://REPLACE-WITH-RAILWAY-HOST/api/v1/uploads";

// Identifies this necklace to the FastAPI backend and determines which
// account its photos are attributed to. Required — the server returns 401
// without it. Generate one with:
//   cd logai-server && .venv/bin/python -m scripts.seed_device_key --user-id <uuid>
// and paste the printed key into secrets.h as DEVICE_KEY.
const char* deviceKey = DEVICE_KEY;

// Time between photos, in milliseconds.
#define PHOTO_INTERVAL_MS 10000

// Camera pin map — taken from the official Seeed XIAO ESP32S3 Sense example.
// Do not change: these are fixed by the board's hardware.
#define PWDN_GPIO_NUM     -1
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM     10
#define SIOD_GPIO_NUM     40
#define SIOC_GPIO_NUM     39
#define Y9_GPIO_NUM       48
#define Y8_GPIO_NUM       11
#define Y7_GPIO_NUM       12
#define Y6_GPIO_NUM       14
#define Y5_GPIO_NUM       16
#define Y4_GPIO_NUM       18
#define Y3_GPIO_NUM       17
#define Y2_GPIO_NUM       15
#define VSYNC_GPIO_NUM    38
#define HREF_GPIO_NUM     47
#define PCLK_GPIO_NUM     13

bool initCamera() {
  camera_config_t config;
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer   = LEDC_TIMER_0;
  config.pin_d0       = Y2_GPIO_NUM;
  config.pin_d1       = Y3_GPIO_NUM;
  config.pin_d2       = Y4_GPIO_NUM;
  config.pin_d3       = Y5_GPIO_NUM;
  config.pin_d4       = Y6_GPIO_NUM;
  config.pin_d5       = Y7_GPIO_NUM;
  config.pin_d6       = Y8_GPIO_NUM;
  config.pin_d7       = Y9_GPIO_NUM;
  config.pin_xclk     = XCLK_GPIO_NUM;
  config.pin_pclk     = PCLK_GPIO_NUM;
  config.pin_vsync    = VSYNC_GPIO_NUM;
  config.pin_href     = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn     = PWDN_GPIO_NUM;
  config.pin_reset    = RESET_GPIO_NUM;
  // Camera settings
  config.xclk_freq_hz = 20000000;            // 20 MHz sensor clock
  config.pixel_format = PIXFORMAT_JPEG;      // sensor outputs JPEG directly (no on-device encoding)
  config.grab_mode    = CAMERA_GRAB_LATEST;  // always return the newest frame, drop stale ones
  config.fb_location  = CAMERA_FB_IN_PSRAM;  // frame buffers live in the 8 MB PSRAM
  config.frame_size   = FRAMESIZE_SVGA;      // 800x600 — enough detail for GPT-4o to read labels
  config.jpeg_quality = 8;                   // 0-63, lower = better quality / bigger file
  config.fb_count     = 2;                   // double buffering

  if (psramFound()) {
    Serial.println("PSRAM found!");
  } else {
    // Fallback if PSRAM isn't detected (e.g. "OPI PSRAM" not enabled in
    // Arduino IDE > Tools > PSRAM): use internal RAM with a single buffer.
    Serial.println("No PSRAM — adjusting config");
    config.fb_location = CAMERA_FB_IN_DRAM;
    config.fb_count    = 1;
    config.frame_size  = FRAMESIZE_SVGA;
  }

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("Camera failed: 0x%x\n", err);
    return false;
  }

  Serial.println("Camera ready!");
  return true;
}

void connectWiFi() {
  WiFi.begin(ssid, password);
  Serial.print("Connecting to WiFi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.println("\nWiFi connected!");
  Serial.println(WiFi.localIP());
}

void sendPhoto() {
  // Discard a few frames so the sensor adjusts exposure before capturing
  for (int i = 0; i < 4; i++) {
    camera_fb_t* dummy = esp_camera_fb_get();
    if (dummy) esp_camera_fb_return(dummy);
    delay(100);
  }

  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) {
    Serial.println("Photo error");
    return;
  }

  Serial.printf("Photo taken — %d bytes\n", fb->len);

  WiFiClientSecure client;
  client.setInsecure();  // Railway uses HTTPS; skip cert verification on ESP32
  HTTPClient http;
  http.begin(client, serverUrl);
  http.setTimeout(30000);

  String boundary = "----logai";
  String contentType = "multipart/form-data; boundary=" + boundary;
  http.addHeader("Content-Type", contentType);
  http.addHeader("Authorization", String("Bearer ") + deviceKey);

  String bodyStart = "--" + boundary + "\r\n";
  bodyStart += "Content-Disposition: form-data; name=\"photo\"; filename=\"photo.jpg\"\r\n";
  bodyStart += "Content-Type: image/jpeg\r\n\r\n";
  String bodyEnd = "\r\n--" + boundary + "--\r\n";

  int totalLen = bodyStart.length() + fb->len + bodyEnd.length();
  uint8_t* body = (uint8_t*)malloc(totalLen);

  memcpy(body, bodyStart.c_str(), bodyStart.length());
  memcpy(body + bodyStart.length(), fb->buf, fb->len);
  memcpy(body + bodyStart.length() + fb->len, bodyEnd.c_str(), bodyEnd.length());

  esp_camera_fb_return(fb);

  int httpCode = http.POST(body, totalLen);
  free(body);

  if (httpCode == 200) {
    String response = http.getString();
    Serial.println("Server: " + response);
  } else {
    Serial.println("Server error: " + String(httpCode));
    Serial.println("Server response: " + http.getString());
  }

  http.end();
}

void setup() {
  Serial.begin(115200);
  delay(2000);
  Serial.println("Starting log.ai necklace...");
  initCamera();
  connectWiFi();
}

void loop() {
  Serial.println("Taking photo...");
  sendPhoto();
  Serial.printf("Waiting %d seconds...\n", PHOTO_INTERVAL_MS / 1000);
  delay(PHOTO_INTERVAL_MS);
}
