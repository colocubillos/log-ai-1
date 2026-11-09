// Laptop tests for motion.h with synthetic scenes (no hardware needed):
//   g++ -std=c++17 -O2 necklace_logai/tests/motion_test.cpp -o /tmp/motion_test && /tmp/motion_test
#include <stdio.h>
#include <stdlib.h>
#include "../motion.h"

using motion::Detector;
using motion::Event;

static const int W = 25, H = 18;
static int failures = 0;

// A textured, static "table" scene with a little sensor noise.
static void scene(uint8_t* g, int shift = 0, unsigned seed = 0) {
  srand(seed);
  for (int y = 0; y < H; y++)
    for (int x = 0; x < W; x++) {
      int xs = x + shift;
      int base = 90 + ((xs * 37 + y * 53) % 60) + ((xs / 5 + y / 4) % 2) * 40;
      g[y * W + x] = (uint8_t)(base + (rand() % 7) - 3);
    }
}

// Dark blob (a hand) of bw x bh blocks with its top-left at (bx, by).
static void blob(uint8_t* g, int bx, int by, int bw = 6, int bh = 5, uint8_t v = 25) {
  for (int y = by; y < by + bh; y++)
    for (int x = bx; x < bx + bw; x++)
      if (x >= 0 && x < W && y >= 0 && y < H) g[y * W + x] = v;
}

struct Counts { int rise = 0, near_ = 0, moved = 0; };

static Counts run(Detector& d, int frames, void (*make)(uint8_t*, int)) {
  Counts c;
  uint8_t g[W * H];
  for (int f = 0; f < frames; f++) {
    make(g, f);
    Event e = d.update(g);
    if (e == Event::Rise) c.rise++;
    if (e == Event::Near) c.near_++;
    if (e == Event::CameraMoved) c.moved++;
  }
  return c;
}

static void check(const char* label, bool ok) {
  printf("%s %s\n", ok ? "PASS" : "FAIL", label);
  if (!ok) failures++;
}

// 20 still frames, then a hand rising from the plate (bottom) out the top over
// ~0.8 s, then still again.
static void biteScene(uint8_t* g, int f) {
  scene(g, 0, f);
  int t = f - 20;
  if (t >= 0 && t < 8) blob(g, 9, 14 - t * 2);
}

static void downScene(uint8_t* g, int f) {  // hand going back down only
  scene(g, 0, f);
  int t = f - 20;
  if (t >= 0 && t < 8) blob(g, 9, -3 + t * 2);
}

static void sidewaysScene(uint8_t* g, int f) {  // hand crossing mid-frame
  scene(g, 0, f);
  int t = f - 20;
  if (t >= 0 && t < 10) blob(g, -4 + t * 3, 7);
}

static void walkScene(uint8_t* g, int f) {  // wearer turning: whole scene slides
  scene(g, f >= 20 ? (f - 20) * 2 : 0, f);
}

static void nearScene(uint8_t* g, int f) {  // a cup right in front of the lens
  scene(g, 0, f);
  if (f >= 25 && f < 30) memset(g, 30 + (f % 3), W * H);
}

// A rising hand after which the camera now points elsewhere (scene changed).
static void sceneChangeBite(uint8_t* g, int f) {
  scene(g, f >= 28 ? 5 : 0, f);
  for (int i = 0; f >= 28 && i < W * H; i++) g[i] = (uint8_t)(g[i] / 2 + 10);
  int t = f - 20;
  if (t >= 0 && t < 8) blob(g, 9, 14 - t * 2);
}

static void stillScene(uint8_t* g, int f) { scene(g, 0, f); }

static void threeBites(uint8_t* g, int f) {  // bites ~3 s apart
  scene(g, 0, f);
  int t = f % 30 - 10;
  if (t >= 0 && t < 8) blob(g, 8 + (f / 30), 14 - t * 2);
}

int main() {
  { Detector d; Counts c = run(d, 60, stillScene); check("still scene: no events", c.rise == 0 && c.near_ == 0); }
  { Detector d; Counts c = run(d, 60, biteScene); check("hand rising to the mouth: one rise", c.rise == 1); }
  { Detector d; Counts c = run(d, 60, downScene); check("hand going down: no rise", c.rise == 0); }
  { Detector d; Counts c = run(d, 60, sidewaysScene); check("hand crossing sideways: no rise", c.rise == 0); }
  { Detector d; Counts c = run(d, 60, walkScene); check("whole scene moving: no rise, camera-moved", c.rise == 0 && c.moved > 0); }
  { Detector d; Counts c = run(d, 60, nearScene); check("lens covered up close: no bite (near off)", c.near_ == 0 && c.rise == 0); }
  {
    motion::Config cfg;
    cfg.nearEnabled = true;
    Detector d(cfg);
    Counts c = run(d, 60, nearScene);
    check("near enabled: lens covered fires near", c.near_ >= 1 && c.rise == 0);
  }
  { Detector d; Counts c = run(d, 60, sceneChangeBite); check("hand rises but scene does not come back: no bite", c.rise == 0); }
  { Detector d; Counts c = run(d, 90, threeBites); check("three bites: three rises", c.rise == 3); }

  {  // camera mounted upside down: mouth at the bottom edge of the image
    motion::Config cfg;
    cfg.mouthEdge = motion::MOUTH_BOTTOM;
    Detector up(cfg), down(cfg);
    check("mouth at bottom: rising hand ignored", run(up, 60, biteScene).rise == 0);
    check("mouth at bottom: descending hand is the bite", run(down, 60, downScene).rise == 1);
  }

  {  // toGrid averages blocks and ignores RGB/BGR order
    uint8_t rgb[100 * 75 * 3];
    for (int i = 0; i < 100 * 75; i++) { rgb[i * 3] = 200; rgb[i * 3 + 1] = 100; rgb[i * 3 + 2] = 0; }
    uint8_t a[W * H], b[W * H];
    motion::toGrid(rgb, 100, 75, a, W, H);
    for (int i = 0; i < 100 * 75; i++) { rgb[i * 3] = 0; rgb[i * 3 + 2] = 200; }
    motion::toGrid(rgb, 100, 75, b, W, H);
    check("toGrid: luma 100, order-independent", a[0] == 100 && b[W * H - 1] == 100);
  }

  printf(failures ? "\n%d FAILED\n" : "\nall passed\n", failures);
  return failures ? 1 : 0;
}
