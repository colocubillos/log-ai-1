import subprocess, sys, threading, time, serial
port, out = sys.argv[1], sys.argv[2]
PLAN = [("intro", "Recording starts in 15 seconds. Hold the camera at your chest, lens forward, and turn up your volume.", 15)]
PLAN += [("still", "Stay still.", 10)]
PLAN += [("bite", "Take a bite.", 9)] * 6
PLAN += [("sideways", "Move your hand sideways in front of the camera.", 8)] * 4
PLAN += [("turn", "Turn your body.", 8)] * 3
PLAN += [("face", "Touch your face.", 8)] * 3
PLAN += [("drink", "Take a drink.", 9)] * 2
PLAN += [("talk", "Talk and move your hands for fifteen seconds.", 15)]
PLAN += [("still", "Stay still.", 10), ("done", "Done. Thank you.", 2)]
s = serial.Serial(port, 115200, timeout=0.2)
f = open(out, "w")
lock = threading.Lock()
stop = False
def reader():
    while not stop:
        line = s.readline()
        if line:
            with lock:
                f.write(f"{time.time():.2f} {line.decode(errors='replace').rstrip()}\n")
threading.Thread(target=reader, daemon=True).start()
for label, text, secs in PLAN:
    with lock:
        f.write(f"{time.time():.2f} L {label}\n"); f.flush()
    subprocess.Popen(["say", text])
    time.sleep(secs)
stop = True; time.sleep(0.5); f.close()
