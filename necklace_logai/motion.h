/*
 * Hand-to-mouth trigger for a chest-worn, forward-facing camera.
 *
 * Pure C++ (no Arduino headers) so it also compiles on a laptop for tests:
 *   g++ -std=c++17 -O2 necklace_logai/tests/motion_test.cpp -o /tmp/motion_test && /tmp/motion_test
 *
 * Input: a small grayscale grid (block means of a downscaled frame), one per
 * frame at ~10 fps. Output, per frame, one Event:
 *
 *   Rise         something started on the plate side of the frame, moved
 *                toward the mouth edge (the mouth itself is above the frame),
 *                and then the scene settled back to how it looked before —
 *                a bite or a drink (a hand to the face can still pass; the
 *                server's photo check tells them apart). Fires once the
 *                motion settles, ~0.2-1 s after the hand leaves.
 *   Near         (off by default) something very close covered the lens.
 *
 * Tuned on a voice-labeled recording (tests/record.py + tests/replay.cpp):
 * bites move a medium-sized patch (<55% of the frame) up from the plate and
 * the plate comes back; waving close to the lens, turning and exposure jumps
 * change most of the frame or leave a different scene.
 *   CameraMoved  most of the frame changed at once with normal contrast —
 *                the wearer walked/turned or exposure jumped; ignored.
 *
 * The trigger is deliberately sensitive: a false trigger costs one photo and a
 * cheap check, a missed meal costs the meal.
 */
#pragma once
#include <stdint.h>
#include <string.h>
#include <math.h>

namespace motion {

static const int MAX_W = 32;
static const int MAX_H = 32;

enum class Event { None, Rise, Near, CameraMoved };

enum MouthEdge { MOUTH_TOP = 0, MOUTH_BOTTOM = 1, MOUTH_LEFT = 2, MOUTH_RIGHT = 3 };

struct Config {
  int width = 25, height = 18;   // grid size (100x75 frame in 4x4 blocks)
  int mouthEdge = MOUTH_TOP;     // which image edge faces the mouth (camera mounting)
  uint8_t diffThreshold = 14;    // block brightness change (0-255) that counts as motion
  float minArea = 0.03f;         // fraction of blocks changed: below this = still
  float globalArea = 0.50f;      // above this = whole frame changed (camera moved / near)
  float spreadArea = 0.25f;      // ...or this much, spread over every quadrant (a pan/tilt;
  float spreadQuadrant = 0.20f;  //    a hand only changes part of the frame)
  float riseMin = 0.36f;         // centroid travel toward the mouth edge (fraction of frame)
  float mouthZone = 0.70f;       // ...ending at least this close to the mouth edge (0..1)
  int windowFrames = 15;         // rise must happen within this many frames (~1.5 s)
  float startZone = 0.40f;       // the motion must start at most this far from the plate edge
  float maxArea = 0.55f;         // a bite never changes more than this much of the frame at once
  float returnDist = 20.0f;      // after settling, mean |grid - pre-motion grid| at most this
  float meanShift = 15.0f;       // ...and overall brightness within this of before
  int settleFrames = 2;          // calm frames that count as "settled"
  int pendingFrames = 20;        // a candidate must settle within this many frames (~2 s)
  bool nearEnabled = false;      // Near events (lens covered up close); off: noisy in tests
  float nearContrast = 0.45f;    // contrast below this fraction of the calm baseline = near
  int refractoryFrames = 10;     // frames to ignore after an event (~1 s)
};

class Detector {
 public:
  explicit Detector(const Config& cfg = Config()) : cfg_(cfg) { reset(); }

  void reset() {
    havePrev_ = false;
    histLen_ = 0;
    refractory_ = 0;
    baselineContrast_ = -1.0f;
    area = progress = contrast = 0.0f;
    haveRef_ = pending_ = false;
    calmRun_ = pendingAge_ = 0;
    episodeMax_ = 0.0f;
  }

  // Per-frame diagnostics for the serial log.
  float area;      // fraction of blocks that changed vs the previous frame
  float progress;  // centroid of the change: 0 = plate edge, 1 = mouth edge
  float contrast;  // spatial std-dev of the grid (0-255)
  float baseline() const { return baselineContrast_; }

  Event update(const uint8_t* grid) {
    const int w = cfg_.width, h = cfg_.height, n = w * h;
    contrast = stddev(grid, n);

    if (!havePrev_) {
      memcpy(prev_, grid, n);
      havePrev_ = true;
      baselineContrast_ = contrast;
      return Event::None;
    }

    // Changed blocks and their centroid along the plate->mouth axis.
    int changed = 0;
    int quad[4] = {0, 0, 0, 0}, quadN[4] = {0, 0, 0, 0};
    float sumP = 0.0f;
    for (int y = 0; y < h; y++) {
      for (int x = 0; x < w; x++) {
        int i = y * w + x;
        int q = (y * 2 >= h ? 2 : 0) + (x * 2 >= w ? 1 : 0);
        quadN[q]++;
        int d = (int)grid[i] - (int)prev_[i];
        if (d < 0) d = -d;
        if (d >= cfg_.diffThreshold) {
          changed++;
          quad[q]++;
          sumP += axis(x, y);
        }
      }
    }
    memcpy(prev_, grid, n);
    area = (float)changed / (float)n;
    progress = changed ? sumP / (float)changed : 0.0f;
    float minQuad = 1.0f;
    for (int q = 0; q < 4; q++) {
      float f = quadN[q] ? (float)quad[q] / quadN[q] : 0.0f;
      if (f < minQuad) minQuad = f;
    }
    const bool whole = area >= cfg_.globalArea || (area >= cfg_.spreadArea && minQuad >= cfg_.spreadQuadrant);
    const bool calm = area < cfg_.minArea;
    calmRun_ = calm ? calmRun_ + 1 : 0;
    const float mean = meanOf(grid, n);

    // Calm frames teach the normal contrast of the scene.
    if (calm) {
      baselineContrast_ = baselineContrast_ < 0 ? contrast : baselineContrast_ * 0.95f + contrast * 0.05f;
    }

    Event result = Event::None;
    if (refractory_ > 0) {
      refractory_--;
    } else if (whole) {
      // Camera moved, exposure jumped or something filled the lens: no bite
      // can be confirmed until the scene has settled again.
      histLen_ = 0;
      pending_ = false;
      episodeMax_ = 1.0f;
      if (cfg_.nearEnabled && baselineContrast_ > 1.0f && contrast < cfg_.nearContrast * baselineContrast_) {
        refractory_ = cfg_.refractoryFrames;
        result = Event::Near;
      } else {
        result = Event::CameraMoved;
      }
    } else {
      if (calm) {
        push(-1.0f);  // still frame: keeps the window moving forward in time
      } else {
        if (area > episodeMax_) episodeMax_ = area;
        push(progress);
        // Lowest point (most plate-side) of the motion within the window.
        float lowest = 2.0f;
        for (int i = 0; i < histLen_ - 1; i++) {
          if (hist_[i] >= 0.0f && hist_[i] < lowest) lowest = hist_[i];
        }
        if (!pending_ && lowest <= cfg_.startZone && progress - lowest >= cfg_.riseMin &&
            progress >= cfg_.mouthZone && episodeMax_ <= cfg_.maxArea) {
          pending_ = true;  // a rise; confirmed once the scene settles back
          pendingAge_ = 0;
        }
      }
      if (pending_) {
        pendingAge_++;
        if (episodeMax_ > cfg_.maxArea || pendingAge_ > cfg_.pendingFrames) {
          pending_ = false;
        } else if (calmRun_ >= cfg_.settleFrames) {
          pending_ = false;
          if (haveRef_ && meanAbsDiff(grid, ref_, n) <= cfg_.returnDist && fabsf(mean - refMean_) <= cfg_.meanShift) {
            histLen_ = 0;
            refractory_ = cfg_.refractoryFrames;
            result = Event::Rise;
          }
        }
      }
    }

    // A settled scene is the reference the next bite must come back to.
    if (calmRun_ >= cfg_.settleFrames && !pending_) {
      memcpy(ref_, grid, n);
      refMean_ = mean;
      haveRef_ = true;
      episodeMax_ = 0.0f;
    }
    return result;
  }

 private:
  Config cfg_;
  uint8_t prev_[MAX_W * MAX_H];
  bool havePrev_;
  float hist_[64];
  int histLen_;
  int refractory_;
  float baselineContrast_;
  uint8_t ref_[MAX_W * MAX_H];
  float refMean_ = 0.0f;
  bool haveRef_, pending_;
  int calmRun_, pendingAge_;
  float episodeMax_;

  static float meanOf(const uint8_t* g, int n) {
    uint32_t s = 0;
    for (int i = 0; i < n; i++) s += g[i];
    return (float)s / n;
  }

  static float meanAbsDiff(const uint8_t* a, const uint8_t* b, int n) {
    uint32_t s = 0;
    for (int i = 0; i < n; i++) s += a[i] > b[i] ? a[i] - b[i] : b[i] - a[i];
    return (float)s / n;
  }

  // 0 at the plate edge, 1 at the mouth edge.
  float axis(int x, int y) const {
    const float fx = cfg_.width > 1 ? (float)x / (cfg_.width - 1) : 0.0f;
    const float fy = cfg_.height > 1 ? (float)y / (cfg_.height - 1) : 0.0f;
    switch (cfg_.mouthEdge) {
      case MOUTH_BOTTOM: return fy;
      case MOUTH_LEFT: return 1.0f - fx;
      case MOUTH_RIGHT: return fx;
      default: return 1.0f - fy;
    }
  }

  void push(float p) {
    int cap = cfg_.windowFrames < 64 ? cfg_.windowFrames : 64;
    if (histLen_ == cap) {
      memmove(hist_, hist_ + 1, (cap - 1) * sizeof(float));
      histLen_--;
    }
    hist_[histLen_++] = p;
  }

  static float stddev(const uint8_t* g, int n) {
    float mean = 0.0f;
    for (int i = 0; i < n; i++) mean += g[i];
    mean /= n;
    float var = 0.0f;
    for (int i = 0; i < n; i++) {
      float d = g[i] - mean;
      var += d * d;
    }
    return sqrtf(var / n);
  }
};

// Average an RGB888 image into a w x h grid of grayscale block means. The
// luma weights are symmetric in R and B, so RGB vs BGR byte order is moot.
inline void toGrid(const uint8_t* rgb, int imgW, int imgH, uint8_t* grid, int w, int h) {
  const int bw = imgW / w, bh = imgH / h;
  for (int gy = 0; gy < h; gy++) {
    for (int gx = 0; gx < w; gx++) {
      uint32_t sum = 0;
      for (int y = gy * bh; y < (gy + 1) * bh; y++) {
        const uint8_t* p = rgb + (y * imgW + gx * bw) * 3;
        for (int x = 0; x < bw; x++, p += 3) sum += (p[0] + 2 * p[1] + p[2]) >> 2;
      }
      grid[gy * w + gx] = (uint8_t)(sum / (bw * bh));
    }
  }
}

inline const char* name(Event e) {
  switch (e) {
    case Event::Rise: return "rise";
    case Event::Near: return "near";
    case Event::CameraMoved: return "camera-moved";
    default: return "none";
  }
}

}  // namespace motion
