/*
 * log.ai necklace — WiFi firmware (Seeed XIAO ESP32-S3 Sense)
 * -----------------------------------------------------------
 * Three states:
 *   WATCH  ~10 fps low-res motion check on the device (motion.h), nothing sent.
 *          A hand rising from the plate toward the mouth (or something right in
 *          front of the lens) triggers one photo.
 *   CHECK  that photo is POSTed to `/api/v1/uploads`; the server's food gate
 *          answers `"eating": true|false|null` in the response.
 *   TRACK  on `eating: true`, a photo every PHOTO_INTERVAL_MS (the server builds
 *          the meal and the app shows it live) until TRACK_EXIT_MS pass without
 *          an eating answer; then back to WATCH.
 * Serial (115200) logs the motion numbers twice a second and every event, for
 * tuning with the necklace on.
 *
 * SETUP FROM A PHONE (no per-user flashing): on first boot the collar opens a WiFi
 * network called "LogAI-Setup". Join it on a phone, a setup page opens, pick the home
 * WiFi (2.4 GHz, e.g. a Personal Hotspot), type its password and the setup code from
 * the app (Profile > Add necklace). The collar trades the code for its own device key
 * and keeps WiFi + key in flash. Hold the BOOT button while powering on (5 s) to wipe
 * them and set up again.
 *
 * OPTIONAL BAKED-IN SETUP: a gitignored `secrets.h` defining WIFI_SSID, WIFI_PASSWORD
 * and DEVICE_KEY is used when nothing has been saved yet (see `secrets.example.h`).
 *
 * Alternative: `../necklace_logai_ble/` streams photos over Bluetooth LE to a
 * phone relay page instead of using WiFi (experimental, not in use).
 */

#include "esp_camera.h"
#include "jpeg_decoder.h"
#include "motion.h"
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <Preferences.h>
#include <WebServer.h>
#include <DNSServer.h>
#if __has_include("secrets.h")
#include "secrets.h"  // optional: WIFI_SSID, WIFI_PASSWORD, DEVICE_KEY
#endif
#ifndef WIFI_SSID
#define WIFI_SSID ""
#define WIFI_PASSWORD ""
#endif
#ifndef DEVICE_KEY
#define DEVICE_KEY ""
#endif

// Staging backend on Railway.
const char* serverBase = "https://log-ai-1-staging.up.railway.app";

// Saved in flash by the setup page (or taken from secrets.h).
String ssid, password, deviceKey;
Preferences prefs;

// Time between photos while TRACKING a meal, in milliseconds.
#define PHOTO_INTERVAL_MS 5000
// Leave TRACK after this long without an "eating" answer.
#define TRACK_EXIT_MS (3UL * 60UL * 1000UL)
// After a trigger photo that was NOT eating, ignore triggers for this long.
#define NOT_EATING_COOLDOWN_MS 15000
// After a failed check (no WiFi / server error), retry sooner.
#define ERROR_COOLDOWN_MS 5000
// Wait after a trigger so the hand has left and the plate is in view.
#define TRIGGER_PHOTO_DELAY_MS 600
// Motion check rate in WATCH.
#define WATCH_FRAME_MS 100
// Which edge of the image faces the mouth. Chest-worn, camera forward, board
// upright = MOUTH_TOP. If bites only register going down, use MOUTH_BOTTOM.
#define MOUTH_EDGE motion::MOUTH_TOP
// 1 = also log every trigger even during cooldown (tuning).
#define LOG_ALL_EVENTS 1
// 1 = bench test: no WiFi/setup, triggers are only logged (no photo sent).
// Build with: arduino-cli compile --build-property "compiler.cpp.extra_flags=-DOFFLINE_TEST=1" ...
#ifndef OFFLINE_TEST
#define OFFLINE_TEST 0
#endif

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

bool connectWiFi(const String& id, const String& pw, int seconds) {
  WiFi.begin(id.c_str(), pw.c_str());
  Serial.print("Connecting to WiFi");
  for (int i = 0; i < seconds * 2 && WiFi.status() != WL_CONNECTED; i++) {
    delay(500);
    Serial.print(".");
  }
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("\nWiFi failed");
    return false;
  }
  Serial.println("\nWiFi connected!");
  Serial.println(WiFi.localIP());
  return true;
}

// ---- setup page (runs only when the collar has no saved WiFi/key) ----

WebServer web(80);
DNSServer dns;

String esc(const String& v) {
  String o;
  for (size_t i = 0; i < v.length(); i++) {
    char c = v[i];
    if (c == '<') o += "&lt;";
    else if (c == '>') o += "&gt;";
    else if (c == '&') o += "&amp;";
    else if (c == '"') o += "&quot;";
    else o += c;
  }
  return o;
}

String page(const String& body) {
  return "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
         "<body style='font-family:sans-serif;max-width:420px;margin:24px auto;padding:0 16px'>"
         "<h2>log.ai necklace setup</h2>" + body + "</body>";
}

void handleRoot() {
  int n = WiFi.scanNetworks();
  String opts;
  for (int i = 0; i < n; i++) opts += "<option value=\"" + esc(WiFi.SSID(i)) + "\">";
  String f = "<form method=post action=/save>"
             "<p>WiFi name (2.4 GHz)<br><input name=s list=n required style='width:100%;font-size:18px'>"
             "<datalist id=n>" + opts + "</datalist></p>"
             "<p>WiFi password<br><input name=p type=password style='width:100%;font-size:18px'></p>"
             "<p>Setup code from the app<br><input name=c autocapitalize=characters style='width:100%;font-size:18px'></p>"
             "<button style='font-size:18px;padding:10px 20px'>Connect</button></form>";
  web.send(200, "text/html", page(f));
}

// Trade the setup code for a device key. Returns "" on failure and sets err.
String claimKey(const String& code, String& err) {
  WiFiClientSecure client;
  client.setInsecure();
  HTTPClient http;
  http.begin(client, String(serverBase) + "/api/v1/devices/claim");
  http.setTimeout(20000);
  http.addHeader("Content-Type", "application/json");
  int httpCode = http.POST("{\"code\":\"" + code + "\"}");
  String resp = http.getString();
  http.end();
  if (httpCode != 200) {
    err = httpCode == 404 ? "That code is wrong or expired. Get a new one in the app." : "Server error " + String(httpCode);
    return "";
  }
  int a = resp.indexOf("\"device_key\":\"");
  if (a < 0) { err = "Unexpected server answer"; return ""; }
  a += 14;
  return resp.substring(a, resp.indexOf('"', a));
}

void handleSave() {
  String s = web.arg("s"), p = web.arg("p"), c = web.arg("c");
  c.trim();
  c.toUpperCase();
  if (!connectWiFi(s, p, 20)) {
    web.send(200, "text/html", page("<p>Could not join that WiFi. Check the name and password, and that it is 2.4 GHz.</p><p><a href=/>Try again</a></p>"));
    return;
  }
  String key = deviceKey;
  if (c.length() > 0) {
    String err;
    key = claimKey(c, err);
    if (key.length() == 0) {
      WiFi.disconnect();
      web.send(200, "text/html", page("<p>" + esc(err) + "</p><p><a href=/>Try again</a></p>"));
      return;
    }
  }
  if (key.length() == 0) {
    web.send(200, "text/html", page("<p>Enter the setup code from the app.</p><p><a href=/>Try again</a></p>"));
    return;
  }
  prefs.putString("ssid", s);
  prefs.putString("pass", p);
  prefs.putString("key", key);
  web.send(200, "text/html", page("<p>Done. The necklace is restarting and will start sending photos. You can close this page and rejoin your normal WiFi.</p>"));
  delay(2000);
  ESP.restart();
}

void runSetupPortal() {
  Serial.println("Setup mode: join WiFi 'LogAI-Setup'");
  WiFi.mode(WIFI_AP_STA);
  WiFi.softAP("LogAI-Setup");
  dns.start(53, "*", WiFi.softAPIP());  // any address opens the setup page
  web.on("/", HTTP_GET, handleRoot);
  web.on("/save", HTTP_POST, handleSave);
  web.onNotFound(handleRoot);
  web.begin();
  while (true) {
    dns.processNextRequest();
    web.handleClient();
    delay(5);
  }
}

// Upload result: 1 = eating, 0 = not eating, -1 = unknown (error / gate failed).
int sendPhoto() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("WiFi down, reconnecting");
    WiFi.reconnect();
    return -1;
  }
  // The sensor streams continuously (WATCH), so exposure is already settled;
  // drop one buffered frame so the photo is fresh.
  camera_fb_t* stale = esp_camera_fb_get();
  if (stale) esp_camera_fb_return(stale);

  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) {
    Serial.println("Photo error");
    return -1;
  }

  Serial.printf("Photo taken — %d bytes\n", fb->len);

  WiFiClientSecure client;
  client.setInsecure();  // Railway uses HTTPS; skip cert verification on ESP32
  HTTPClient http;
  http.begin(client, String(serverBase) + "/api/v1/uploads");
  http.setTimeout(30000);

  String boundary = "----logai";
  String contentType = "multipart/form-data; boundary=" + boundary;
  http.addHeader("Content-Type", contentType);
  http.addHeader("Authorization", "Bearer " + deviceKey);

  String bodyStart = "--" + boundary + "\r\n";
  bodyStart += "Content-Disposition: form-data; name=\"photo\"; filename=\"photo.jpg\"\r\n";
  bodyStart += "Content-Type: image/jpeg\r\n\r\n";
  String bodyEnd = "\r\n--" + boundary + "--\r\n";

  int totalLen = bodyStart.length() + fb->len + bodyEnd.length();
  uint8_t* body = (uint8_t*)malloc(totalLen);
  if (!body) {
    esp_camera_fb_return(fb);
    http.end();
    Serial.println("Out of memory for upload");
    return -1;
  }

  memcpy(body, bodyStart.c_str(), bodyStart.length());
  memcpy(body + bodyStart.length(), fb->buf, fb->len);
  memcpy(body + bodyStart.length() + fb->len, bodyEnd.c_str(), bodyEnd.length());

  esp_camera_fb_return(fb);

  int httpCode = http.POST(body, totalLen);
  free(body);

  int result = -1;
  if (httpCode == 200) {
    String response = http.getString();
    Serial.println("Server: " + response);
    if (response.indexOf("\"eating\":true") >= 0) result = 1;
    else if (response.indexOf("\"eating\":false") >= 0) result = 0;
    // A server without the eating answer (older backend) can't tell us:
    // track, so meals are still logged exactly as before.
    else if (response.indexOf("\"eating\"") < 0) result = 1;
  } else {
    Serial.println("Server error: " + String(httpCode));
    Serial.println("Server response: " + http.getString());
  }

  http.end();
  return result;
}

// ---- WATCH: motion trigger ----

static const int SMALL_W = 100, SMALL_H = 75;  // SVGA (800x600) decoded at 1/8
motion::Config motionConfig() {
  motion::Config c;
  c.mouthEdge = MOUTH_EDGE;
  return c;
}
motion::Detector detector(motionConfig());
uint8_t* smallRgb = nullptr;
uint8_t grid[motion::MAX_W * motion::MAX_H];

// Grab a frame, decode it at 1/8 scale and feed the detector.
motion::Event watchFrame() {
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) return motion::Event::None;
  esp_jpeg_image_cfg_t cfg = {};
  cfg.indata = fb->buf;
  cfg.indata_size = fb->len;
  cfg.outbuf = smallRgb;
  cfg.outbuf_size = SMALL_W * SMALL_H * 3;
  cfg.out_format = JPEG_IMAGE_FORMAT_RGB888;
  cfg.out_scale = JPEG_IMAGE_SCALE_1_8;
  esp_jpeg_image_output_t out = {};
  esp_err_t err = esp_jpeg_decode(&cfg, &out);
  esp_camera_fb_return(fb);
  if (err != ESP_OK || out.width != SMALL_W || out.height != SMALL_H) return motion::Event::None;
  motion::Config c = motionConfig();
  motion::toGrid(smallRgb, SMALL_W, SMALL_H, grid, c.width, c.height);
#if OFFLINE_TEST
  // Raw grid for laptop replay/tuning (necklace_logai/tests/replay.cpp).
  static const char* hx = "0123456789abcdef";
  char line[3 + motion::MAX_W * motion::MAX_H * 2];
  int k = 0;
  line[k++] = 'G'; line[k++] = ' ';
  for (int i = 0; i < c.width * c.height; i++) { line[k++] = hx[grid[i] >> 4]; line[k++] = hx[grid[i] & 15]; }
  line[k] = 0;
  Serial.println(line);
#endif
  return detector.update(grid);
}

enum State { WATCH, TRACK };
State state = WATCH;
unsigned long cooldownUntil = 0, lastEatingAt = 0, lastPhotoAt = 0, lastLogAt = 0;
int framesSinceLog = 0;

void startTracking(const char* why) {
  state = TRACK;
  lastEatingAt = millis();
  lastPhotoAt = millis();
  Serial.printf(">>> TRACK (%s): photo every %d s\n", why, PHOTO_INTERVAL_MS / 1000);
}

void loopWatch() {
  unsigned long start = millis();
  motion::Event e = watchFrame();
  framesSinceLog++;

  if (start - lastLogAt >= 500) {
    float fps = framesSinceLog * 1000.0f / (start - lastLogAt);
    Serial.printf("watch area=%.2f prog=%.2f contrast=%.0f/%.0f fps=%.1f%s\n", detector.area, detector.progress,
                  detector.contrast, detector.baseline(), fps, millis() < cooldownUntil ? " (cooldown)" : "");
    lastLogAt = start;
    framesSinceLog = 0;
  }

  if (e == motion::Event::Rise || e == motion::Event::Near) {
    bool cooling = millis() < cooldownUntil;
    if (LOG_ALL_EVENTS || !cooling) Serial.printf("EVENT %s%s\n", motion::name(e), cooling ? " (ignored, cooldown)" : "");
    if (!cooling && OFFLINE_TEST) {
      Serial.println("TRIGGER (offline test: a photo would be sent now)");
      cooldownUntil = millis() + 2000;
      detector.reset();
    } else if (!cooling) {
      delay(TRIGGER_PHOTO_DELAY_MS);
      Serial.println("CHECK: is this eating?");
      int r = sendPhoto();
      if (r == 1) {
        startTracking(motion::name(e));
      } else {
        cooldownUntil = millis() + (r == 0 ? NOT_EATING_COOLDOWN_MS : ERROR_COOLDOWN_MS);
        Serial.printf("CHECK: %s, back to watching\n", r == 0 ? "not eating" : "unknown (error)");
      }
      detector.reset();
    }
  }

  unsigned long spent = millis() - start;
  if (spent < WATCH_FRAME_MS) delay(WATCH_FRAME_MS - spent);
}

void loopTrack() {
  if (millis() - lastPhotoAt >= PHOTO_INTERVAL_MS) {
    lastPhotoAt = millis();
    Serial.println("TRACK: photo");
    if (sendPhoto() == 1) lastEatingAt = millis();
  }
  if (millis() - lastEatingAt >= TRACK_EXIT_MS) {
    Serial.println("<<< WATCH: no eating for a while");
    state = WATCH;
    detector.reset();
    return;
  }
  // Keep the sensor's buffers fresh so the next photo is current.
  camera_fb_t* fb = esp_camera_fb_get();
  if (fb) esp_camera_fb_return(fb);
  delay(100);
}

void setup() {
  Serial.begin(115200);
  delay(2000);
  Serial.println("Starting log.ai necklace...");

#if OFFLINE_TEST
  Serial.println("OFFLINE TEST: motion only, nothing is sent");
  initCamera();
  smallRgb = (uint8_t*)heap_caps_malloc(SMALL_W * SMALL_H * 3, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  return;
#endif
  prefs.begin("logai", false);
  // Hold BOOT (GPIO0) for 5 s at power-on to forget WiFi + key and run setup again.
  pinMode(0, INPUT_PULLUP);
  if (digitalRead(0) == LOW) {
    delay(5000);
    if (digitalRead(0) == LOW) {
      prefs.clear();
      Serial.println("Settings cleared");
    }
  }
  ssid = prefs.getString("ssid", WIFI_SSID);
  password = prefs.getString("pass", WIFI_PASSWORD);
  deviceKey = prefs.getString("key", DEVICE_KEY);

  if (ssid.length() == 0 || deviceKey.length() == 0) runSetupPortal();  // never returns

  initCamera();
  smallRgb = (uint8_t*)heap_caps_malloc(SMALL_W * SMALL_H * 3, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!smallRgb) smallRgb = (uint8_t*)malloc(SMALL_W * SMALL_H * 3);
  // Saved WiFi unreachable (moved house, hotspot off): fall back to setup after a minute.
  if (!connectWiFi(ssid, password, 60)) runSetupPortal();
}

void loop() {
  if (state == TRACK) loopTrack();
  else loopWatch();
}
