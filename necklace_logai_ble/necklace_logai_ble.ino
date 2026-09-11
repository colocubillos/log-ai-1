/*
 * log.ai necklace — BLE firmware (Seeed XIAO ESP32-S3 Sense)
 * ----------------------------------------------------------
 * Instead of joining a WiFi hotspot, the collar now advertises itself over
 * Bluetooth Low Energy as "log.ai". A phone (running the Web Bluetooth relay
 * page in the Bluefy browser) connects, receives each JPEG photo in small
 * chunks, reassembles it, and forwards it to the Railway server. This removes
 * the hotspot dependency entirely — the collar needs no WiFi credentials.
 *
 * PROTOCOL (very simple, self-healing):
 *   - CONTROL characteristic (NOTIFY + WRITE):
 *       phone -> collar : write 1 byte 0x01 to start streaming, 0x00 to pause
 *       collar -> phone : notifies a 4-byte little-endian uint32 = size of the
 *                         JPEG that is about to be streamed (a "frame header")
 *   - DATA characteristic (NOTIFY):
 *       collar -> phone : the JPEG bytes, in <=180-byte chunks
 *
 * The phone knows a photo is complete once it has received `size` data bytes.
 * If a frame is ever dropped/corrupted, the next CONTROL header simply resets
 * the phone's buffer — so a bad photo just gets superseded ~6s later.
 *
 * Because BLE throughput is low, the camera runs at QVGA (320x240) so each
 * photo is only ~8-15 KB and transfers in a second or two.
 */

#include "esp_camera.h"
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>

// ---- BLE identifiers ----
#define DEVICE_NAME    "log.ai"
#define SERVICE_UUID   "4a8f0001-2c3d-4e5f-8a9b-1c2d3e4f5a6b"
#define CONTROL_UUID   "4a8f0002-2c3d-4e5f-8a9b-1c2d3e4f5a6b"  // NOTIFY + WRITE
#define DATA_UUID      "4a8f0003-2c3d-4e5f-8a9b-1c2d3e4f5a6b"  // NOTIFY

#define CHUNK_SIZE     180     // safe under iOS's negotiated notification size (~182)
#define CHUNK_DELAY_MS 15      // small gap so the BLE stack doesn't overflow & drop chunks
#define PHOTO_PERIOD_MS 6000   // wait between photos while connected

// On-board orange LED (active LOW) — handy visual feedback during the demo.
#ifndef LED_BUILTIN
#define LED_BUILTIN 21
#endif

// ---- Camera pins (Seeed XIAO ESP32S3 Sense — official example) ----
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

// ---- BLE state ----
BLEServer*         pServer          = nullptr;
BLECharacteristic* pControl         = nullptr;
BLECharacteristic* pData            = nullptr;
volatile bool      deviceConnected  = false;
volatile bool      oldConnected     = false;
volatile bool      streamingEnabled = false;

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
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;
  config.grab_mode    = CAMERA_GRAB_LATEST;
  config.fb_location  = CAMERA_FB_IN_PSRAM;
  // Low resolution on purpose — BLE is slow, so keep each JPEG small.
  config.frame_size   = FRAMESIZE_QVGA;   // 320x240
  config.jpeg_quality = 12;               // higher number = smaller file
  config.fb_count     = 2;

  if (!psramFound()) {
    Serial.println("No PSRAM — adjusting config");
    config.fb_location = CAMERA_FB_IN_DRAM;
    config.fb_count    = 1;
  }

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("Camera failed: 0x%x\n", err);
    return false;
  }
  Serial.println("Camera ready!");
  return true;
}

// ---- BLE callbacks ----
class ServerCallbacks : public BLEServerCallbacks {
  void onConnect(BLEServer* s) override {
    deviceConnected = true;
    Serial.println("Phone connected");
  }
  void onDisconnect(BLEServer* s) override {
    deviceConnected  = false;
    streamingEnabled = false;
    Serial.println("Phone disconnected");
  }
};

class ControlCallbacks : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic* c) override {
    uint8_t* d   = c->getData();
    size_t   len = c->getLength();
    if (len > 0) {
      streamingEnabled = (d[0] != 0);
      Serial.printf("Streaming %s by phone\n", streamingEnabled ? "STARTED" : "paused");
    }
  }
};

void initBLE() {
  BLEDevice::init(DEVICE_NAME);
  BLEDevice::setMTU(247);  // request a larger MTU; iOS negotiates the final value

  pServer = BLEDevice::createServer();
  pServer->setCallbacks(new ServerCallbacks());

  BLEService* service = pServer->createService(SERVICE_UUID);

  pControl = service->createCharacteristic(
      CONTROL_UUID,
      BLECharacteristic::PROPERTY_NOTIFY | BLECharacteristic::PROPERTY_WRITE);
  pControl->addDescriptor(new BLE2902());
  pControl->setCallbacks(new ControlCallbacks());

  pData = service->createCharacteristic(
      DATA_UUID, BLECharacteristic::PROPERTY_NOTIFY);
  pData->addDescriptor(new BLE2902());

  service->start();

  BLEAdvertising* adv = BLEDevice::getAdvertising();
  adv->addServiceUUID(SERVICE_UUID);   // lets the web page filter by service
  adv->setScanResponse(true);
  adv->setMinPreferred(0x06);
  BLEDevice::startAdvertising();
  Serial.println("BLE advertising as \"" DEVICE_NAME "\"");
}

// Stream one JPEG: notify the size header on CONTROL, then the bytes on DATA.
void streamPhoto() {
  // Discard a few frames so exposure settles before the real capture.
  for (int i = 0; i < 3; i++) {
    camera_fb_t* dummy = esp_camera_fb_get();
    if (dummy) esp_camera_fb_return(dummy);
    delay(80);
  }

  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) {
    Serial.println("Photo error");
    return;
  }
  uint32_t len = fb->len;
  Serial.printf("Photo %u bytes -> streaming over BLE\n", len);

  // Frame header: 4-byte little-endian size on CONTROL.
  uint8_t hdr[4] = { (uint8_t)(len), (uint8_t)(len >> 8),
                     (uint8_t)(len >> 16), (uint8_t)(len >> 24) };
  pControl->setValue(hdr, 4);
  pControl->notify();
  delay(30);

  // Stream the JPEG in chunks.
  size_t sent = 0;
  while (sent < len && deviceConnected) {
    size_t chunk = (len - sent > CHUNK_SIZE) ? CHUNK_SIZE : (len - sent);
    pData->setValue(fb->buf + sent, chunk);
    pData->notify();
    sent += chunk;
    delay(CHUNK_DELAY_MS);
  }

  esp_camera_fb_return(fb);
  Serial.println(deviceConnected ? "Photo sent" : "Aborted (disconnected mid-send)");
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("Starting log.ai necklace (BLE mode)...");

  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, HIGH);  // LED off (active LOW)

  if (!initCamera()) {
    Serial.println("Camera init failed — halting");
    while (true) delay(1000);
  }
  initBLE();
}

void loop() {
  // Re-advertise after a disconnect so the phone can reconnect.
  if (!deviceConnected && oldConnected) {
    delay(500);
    pServer->startAdvertising();
    Serial.println("Re-advertising...");
    oldConnected = false;
  }
  if (deviceConnected && !oldConnected) {
    oldConnected = true;
  }

  // LED on when a phone is connected.
  digitalWrite(LED_BUILTIN, deviceConnected ? LOW : HIGH);

  if (deviceConnected && streamingEnabled) {
    streamPhoto();
    // Wait between photos, but bail out quickly if the phone leaves.
    for (int i = 0; i < PHOTO_PERIOD_MS / 100 && deviceConnected; i++) {
      delay(100);
    }
  } else {
    delay(100);
  }
}
