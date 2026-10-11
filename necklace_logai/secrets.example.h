// Copy this file to `secrets.h` (same folder) and fill in your values.
// `secrets.h` is gitignored — never commit real credentials.

#pragma once

// WiFi network the necklace joins (e.g. an iPhone Personal Hotspot).
// The ESP32-S3 only supports 2.4 GHz networks.
#define WIFI_SSID     "your-wifi-name"
#define WIFI_PASSWORD "your-wifi-password"

// Device key identifying this necklace to the backend. Generate one with:
//   cd logai-server && .venv/bin/python -m scripts.seed_device_key --user-id <uuid>
// It is printed once — paste it here.
#define DEVICE_KEY "paste-the-key-printed-by-seed_device_key"
