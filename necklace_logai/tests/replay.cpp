// Replay a labeled recording through motion.h and score it.
//
// Record (necklace flashed with -DOFFLINE_TEST=1; the Mac speaks each cue):
//   python record.py /dev/cu.usbmodemXXX session.log
// Lines: "<unix_ts> G <hex grid>" per frame, "<unix_ts> L <label>" per cue.
//
// Build + run:
//   g++ -std=c++17 -O2 necklace_logai/tests/replay.cpp -o /tmp/replay
//   /tmp/replay session.log [--search]
//
// A cue is "caught" when a Rise/Near fires within its segment. bite/drink
// should be caught; still/sideways/turn/talk should not. face is reported but
// not scored (a hand to the face looks like a bite; the server tells them
// apart). --search tries a grid of thresholds and prints the best few.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <string>
#include <vector>
#include <algorithm>
#include "../motion.h"

struct Frame { double t; std::vector<uint8_t> g; };
struct Cue { double t; std::string label; };

static bool positive(const std::string& l) { return l == "bite" || l == "drink"; }
static bool scored_negative(const std::string& l) {
  return l == "still" || l == "sideways" || l == "turn" || l == "talk";
}

struct Score { int tp = 0, pos = 0, fp = 0, neg = 0, faceHits = 0, faces = 0, triggers = 0; };

static Score run(const std::vector<Frame>& frames, const std::vector<Cue>& cues, const motion::Config& cfg,
                 bool verbose) {
  motion::Detector d(cfg);
  Score s;
  std::vector<int> hits(cues.size(), 0);
  size_t ci = 0;
  for (const Frame& f : frames) {
    while (ci + 1 < cues.size() && cues[ci + 1].t <= f.t) ci++;
    if (cues.empty() || f.t < cues[0].t) continue;
    motion::Event e = d.update(f.g.data());
    if (e == motion::Event::Rise || e == motion::Event::Near) {
      s.triggers++;
      hits[ci]++;
      if (verbose) printf("  %7.1fs %-5s during %s\n", f.t - cues[0].t, motion::name(e), cues[ci].label.c_str());
    }
  }
  for (size_t i = 0; i < cues.size(); i++) {
    const std::string& l = cues[i].label;
    if (positive(l)) { s.pos++; if (hits[i]) s.tp++; }
    else if (scored_negative(l)) { s.neg++; if (hits[i]) s.fp++; }
    else if (l == "face") { s.faces++; if (hits[i]) s.faceHits++; }
  }
  return s;
}

int main(int argc, char** argv) {
  if (argc < 2) { fprintf(stderr, "usage: replay session.log [--search]\n"); return 2; }
  FILE* fp = fopen(argv[1], "r");
  if (!fp) { perror(argv[1]); return 2; }
  std::vector<Frame> frames;
  std::vector<Cue> cues;
  static char line[8192];
  const motion::Config base;
  const int n = base.width * base.height;
  while (fgets(line, sizeof line, fp)) {
    double t;
    char kind[4], rest[4096];
    if (sscanf(line, "%lf %3s %4095s", &t, kind, rest) != 3) continue;
    if (!strcmp(kind, "L")) cues.push_back({t, rest});
    else if (!strcmp(kind, "G") && (int)strlen(rest) == n * 2) {
      Frame f{t, std::vector<uint8_t>(n)};
      for (int i = 0; i < n; i++) { unsigned v; sscanf(rest + 2 * i, "%2x", &v); f.g[i] = (uint8_t)v; }
      frames.push_back(std::move(f));
    }
  }
  fclose(fp);
  printf("%zu frames, %zu cues\n", frames.size(), cues.size());

  bool search = argc > 2 && !strcmp(argv[2], "--search");
  if (!search) {
    Score s = run(frames, cues, base, true);
    printf("caught %d/%d bites+drinks, false alarms %d/%d negatives, face %d/%d, %d triggers\n", s.tp, s.pos, s.fp,
           s.neg, s.faceHits, s.faces, s.triggers);
    return 0;
  }

  struct Row { motion::Config c; Score s; double score; };
  std::vector<Row> rows;
  for (int dt : {14, 18, 24})
    for (float rise : {0.20f, 0.28f, 0.36f})
      for (float zone : {0.55f, 0.62f, 0.70f})
        for (float startZ : {0.30f, 0.40f, 0.50f})
          for (float maxA : {0.35f, 0.45f, 0.55f})
            for (float ret : {6.0f, 10.0f, 14.0f, 20.0f})
              for (float gA : {0.50f, 0.60f}) {
                motion::Config c = base;
                c.diffThreshold = dt; c.riseMin = rise; c.mouthZone = zone; c.startZone = startZ;
                c.maxArea = maxA; c.returnDist = ret; c.globalArea = gA;
                Score s = run(frames, cues, c, false);
                // Missing a bite costs more than a false alarm (one cheap photo).
                double score = 2.0 * s.tp / std::max(1, s.pos) - 1.0 * s.fp / std::max(1, s.neg);
                rows.push_back({c, s, score});
              }
  std::sort(rows.begin(), rows.end(), [](const Row& a, const Row& b) { return a.score > b.score; });
  // Trade-off: the most bites caught at each false-alarm count.
  printf("trade-off (false alarms -> best catch):\n");
  for (int f = 0; f <= 10; f++) {
    const Row* best = nullptr;
    for (const Row& r : rows)
      if (r.s.fp == f && (!best || r.s.tp > best->s.tp || (r.s.tp == best->s.tp && r.s.triggers < best->s.triggers))) best = &r;
    if (best)
      printf("  false %d/%d: caught %d/%d, face %d/%d, triggers %d (diff=%d rise=%.2f zone=%.2f start=%.2f maxArea=%.2f return=%.0f global=%.2f)\n",
             f, best->s.neg, best->s.tp, best->s.pos, best->s.faceHits, best->s.faces, best->s.triggers,
             best->c.diffThreshold, best->c.riseMin, best->c.mouthZone, best->c.startZone, best->c.maxArea,
             best->c.returnDist, best->c.globalArea);
  }
  return 0;
}
