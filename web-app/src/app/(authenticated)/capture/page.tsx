"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type UploadResponse } from "@/lib/api";
import { getAccessToken } from "@/lib/supabase/token";

// "Phone as necklace": snap a frame from the rear camera on a fixed cadence and
// upload each one with pipeline=episode, so the eating-episode state machine
// sees exactly what it would see from the hardware.
const INTERVAL_MS = 10_000;
const INTERVAL_OPTIONS: readonly { label: string; ms: number }[] = [
  { label: "5 s (fast test)", ms: 5_000 },
  { label: "10 s (necklace cadence)", ms: INTERVAL_MS },
];
// Long side of the uploaded frame. The backend recompresses anyway; this keeps
// each upload small on a phone connection.
const MAX_EDGE_PX = 1024;
const JPEG_QUALITY = 0.85;
const THUMBS_KEPT = 5;
// How long to wait for the first decoded video frame before giving up on the
// immediate first shot (the interval keeps going regardless).
const VIDEO_READY_TIMEOUT_MS = 3_000;

type Phase = "idle" | "starting" | "capturing" | "stopped";

interface Thumb {
  id: number;
  url: string;
}

interface Counters {
  sent: number;
  accepted: number;
  failed: number;
}

const ZERO: Counters = { sent: 0, accepted: 0, failed: 0 };

function cameraErrorMessage(e: unknown): string {
  const name = e instanceof Error ? e.name : "";
  switch (name) {
    case "NotAllowedError":
    case "SecurityError":
      return "Camera permission denied. Allow camera access for this site in your browser settings, then tap Start again.";
    case "NotFoundError":
    case "OverconstrainedError":
      return "No usable camera found on this device.";
    case "NotReadableError":
      return "The camera is in use by another app. Close it and tap Start again.";
    default:
      return `Could not start the camera${name ? ` (${name})` : ""}.`;
  }
}

function formatElapsed(ms: number): string {
  const total = Math.floor(ms / 1000);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${s.toString().padStart(2, "0")}`;
}

function waitForVideoReady(video: HTMLVideoElement): Promise<void> {
  // HAVE_CURRENT_DATA (2): at least one frame is decoded and drawable.
  if (video.readyState >= 2) return Promise.resolve();
  return new Promise((resolve) => {
    const done = () => {
      video.removeEventListener("loadeddata", done);
      clearTimeout(timer);
      resolve();
    };
    const timer = setTimeout(done, VIDEO_READY_TIMEOUT_MS);
    video.addEventListener("loadeddata", done);
  });
}

function canvasToJpeg(canvas: HTMLCanvasElement): Promise<Blob | null> {
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", JPEG_QUALITY));
}

export default function CapturePage() {
  const [phase, setPhase] = useState<Phase>("idle");
  const [intervalMs, setIntervalMs] = useState<number>(INTERVAL_MS);
  const [cameraError, setCameraError] = useState<string | null>(null);
  const [counters, setCounters] = useState<Counters>(ZERO);
  const [lastResponse, setLastResponse] = useState<UploadResponse | null>(null);
  const [lastError, setLastError] = useState<string | null>(null);
  const [thumbs, setThumbs] = useState<Thumb[]>([]);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [elapsedMs, setElapsedMs] = useState(0);

  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  // True while an upload is on the wire; the interval skips its tick rather
  // than stacking a second request behind a slow one.
  const inFlightRef = useRef(false);
  const frameSeqRef = useRef(0);
  // Mirror of `thumbs` so object URLs can be revoked from cleanup code that
  // must not depend on render state.
  const thumbsRef = useRef<Thumb[]>([]);

  const releaseCamera = useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
  }, []);

  const captureFrame = useCallback(async () => {
    const video = videoRef.current;
    const canvas = canvasRef.current;
    if (!video || !canvas || !streamRef.current) return;
    if (inFlightRef.current) return;
    // No decoded frame yet (camera still warming up, or the tab was suspended).
    if (video.readyState < 2 || video.videoWidth === 0) return;

    const scale = Math.min(1, MAX_EDGE_PX / Math.max(video.videoWidth, video.videoHeight));
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);

    inFlightRef.current = true;
    try {
      const blob = await canvasToJpeg(canvas);
      if (!blob) {
        setCounters((c) => ({ ...c, sent: c.sent + 1, failed: c.failed + 1 }));
        setLastError("Could not encode the frame as JPEG.");
        return;
      }

      const id = ++frameSeqRef.current;
      const next = [...thumbsRef.current, { id, url: URL.createObjectURL(blob) }];
      const evicted = next.splice(0, Math.max(0, next.length - THUMBS_KEPT));
      evicted.forEach((t) => URL.revokeObjectURL(t.url));
      thumbsRef.current = next;
      setThumbs(next);

      setCounters((c) => ({ ...c, sent: c.sent + 1 }));
      try {
        // getSession() refreshes an expired token, so a long capture session
        // never posts with a stale JWT.
        const token = await getAccessToken();
        const res = await api.uploadFrame(token, blob, "episode");
        setLastResponse(res);
        setLastError(null);
        setCounters((c) => ({ ...c, accepted: c.accepted + 1 }));
      } catch (e) {
        setLastError(e instanceof Error ? e.message : "Upload failed");
        setCounters((c) => ({ ...c, failed: c.failed + 1 }));
      }
    } finally {
      inFlightRef.current = false;
    }
  }, []);

  const start = useCallback(async () => {
    setCameraError(null);
    setLastError(null);
    setLastResponse(null);
    setCounters(ZERO);
    thumbsRef.current.forEach((t) => URL.revokeObjectURL(t.url));
    thumbsRef.current = [];
    setThumbs([]);
    setPhase("starting");

    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      setCameraError("This browser cannot access the camera here. Camera capture needs HTTPS (or localhost).");
      setPhase("idle");
      return;
    }

    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" } },
        audio: false,
      });
    } catch (e) {
      setCameraError(cameraErrorMessage(e));
      setPhase("idle");
      return;
    }

    const video = videoRef.current;
    if (!video) {
      stream.getTracks().forEach((track) => track.stop());
      setCameraError("Video element is not ready. Reload the page and try again.");
      setPhase("idle");
      return;
    }

    streamRef.current = stream;
    video.srcObject = stream;
    try {
      // Called from the Start tap, which is the user gesture iOS Safari requires.
      await video.play();
    } catch (e) {
      releaseCamera();
      setCameraError(cameraErrorMessage(e));
      setPhase("idle");
      return;
    }

    setStartedAt(Date.now());
    setElapsedMs(0);
    setPhase("capturing");

    // First frame right away so the user sees the pipeline react without
    // waiting a full interval; later frames come from the interval effect.
    await waitForVideoReady(video);
    void captureFrame();
  }, [captureFrame, releaseCamera]);

  const stop = useCallback(() => {
    releaseCamera();
    setPhase("stopped");
  }, [releaseCamera]);

  // The interval lives here so changing the cadence mid-session simply
  // re-arms it; Stop and unmount clear it through the same cleanup.
  useEffect(() => {
    if (phase !== "capturing") return;
    const timer = setInterval(() => {
      void captureFrame();
    }, intervalMs);
    return () => clearInterval(timer);
  }, [phase, intervalMs, captureFrame]);

  useEffect(() => {
    if (phase !== "capturing" || startedAt === null) return;
    const tick = setInterval(() => setElapsedMs(Date.now() - startedAt), 1000);
    return () => clearInterval(tick);
  }, [phase, startedAt]);

  // Navigating away must not leave the camera light on.
  useEffect(() => {
    return () => {
      releaseCamera();
      thumbsRef.current.forEach((t) => URL.revokeObjectURL(t.url));
      thumbsRef.current = [];
    };
  }, [releaseCamera]);

  const capturing = phase === "capturing";
  const starting = phase === "starting";

  return (
    <div className="mx-auto max-w-md space-y-6">
      <div>
        <h2 className="text-xl font-semibold">Capture</h2>
        <p className="mt-1 text-sm text-gray-400">
          Use your phone as the necklace: point the rear camera at your food and this page sends
          a frame every {intervalMs / 1000} s through the episode pipeline.
        </p>
      </div>

      <div className="relative overflow-hidden rounded-lg border border-gray-800 bg-black">
        <video
          ref={videoRef}
          playsInline
          muted
          autoPlay
          aria-label="Live camera preview"
          className={`aspect-[3/4] w-full object-cover ${capturing ? "" : "opacity-40"}`}
        />
        {!capturing && (
          <div className="absolute inset-0 flex items-center justify-center p-6 text-center text-sm text-gray-400">
            {starting
              ? "Starting camera…"
              : phase === "stopped"
                ? "Camera stopped."
                : "Tap Start to open the rear camera."}
          </div>
        )}
        {capturing && (
          <span className="absolute left-3 top-3 flex items-center gap-2 rounded-full bg-black/70 px-2 py-0.5 text-xs font-medium text-red-300">
            <span className="h-2 w-2 rounded-full bg-red-500" aria-hidden="true" />
            Recording · {formatElapsed(elapsedMs)}
          </span>
        )}
      </div>
      <canvas ref={canvasRef} className="hidden" aria-hidden="true" />

      {cameraError && (
        <p role="alert" className="rounded border border-red-900 bg-red-950 p-3 text-sm text-red-300">
          {cameraError}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-3">
        {capturing ? (
          <button
            onClick={stop}
            aria-label="Stop capturing"
            className="rounded bg-red-700 px-4 py-2 text-sm font-medium text-white hover:bg-red-600"
          >
            Stop
          </button>
        ) : (
          <button
            onClick={() => void start()}
            disabled={starting}
            aria-label="Start capturing"
            className="rounded bg-white px-4 py-2 text-sm font-medium text-gray-950 hover:bg-gray-200 disabled:opacity-50"
          >
            {starting ? "Starting…" : "Start"}
          </button>
        )}
        <label className="flex items-center gap-2 text-sm text-gray-400">
          Every
          <select
            value={intervalMs}
            onChange={(e) => setIntervalMs(Number(e.target.value))}
            aria-label="Capture interval"
            className="rounded border border-gray-700 bg-gray-900 px-2 py-1 text-sm text-white"
          >
            {INTERVAL_OPTIONS.map((opt) => (
              <option key={opt.ms} value={opt.ms}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      <section aria-label="Capture status" className="space-y-3 rounded-lg border border-gray-800 p-4">
        <dl className="grid grid-cols-3 gap-2 text-center">
          <div>
            <dt className="text-xs uppercase tracking-wide text-gray-500">Sent</dt>
            <dd className="text-lg font-semibold">{counters.sent}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wide text-gray-500">Accepted</dt>
            <dd className="text-lg font-semibold text-green-300">{counters.accepted}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wide text-gray-500">Failed</dt>
            <dd className={`text-lg font-semibold ${counters.failed > 0 ? "text-red-300" : ""}`}>
              {counters.failed}
            </dd>
          </div>
        </dl>

        <div className="space-y-1 text-sm text-gray-400">
          <p>
            Elapsed: <span className="text-white">{formatElapsed(elapsedMs)}</span>
          </p>
          <p>
            Last response:{" "}
            {lastResponse ? (
              <span className="font-mono text-white">
                {lastResponse.photo_id.slice(0, 8)} · {lastResponse.pipeline}
              </span>
            ) : (
              <span>—</span>
            )}
          </p>
          {lastError && (
            <p className="text-red-400">
              Last upload error: {lastError}
              {capturing && " — still capturing."}
            </p>
          )}
        </div>

        {thumbs.length > 0 && (
          <div className="flex gap-2" aria-label="Last frames sent">
            {thumbs.map((t) => (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                key={t.id}
                src={t.url}
                alt={`Frame ${t.id}`}
                className="h-14 w-14 rounded border border-gray-800 object-cover"
              />
            ))}
          </div>
        )}

        <p className="text-xs text-gray-500">
          Episode opens on the first food frame; closes 7 min after the last one — or tap{" "}
          <strong className="text-gray-300">Finish now</strong> in In progress.
        </p>
      </section>

      <Link href="/episodes" className="block text-sm text-gray-400 underline hover:text-white">
        Go to Episodes (In progress) →
      </Link>
    </div>
  );
}
