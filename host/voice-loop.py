"""Optional host PC microphone or WAV input to local STT and HUD."""
import argparse
import io
import json
import os
import queue
import threading
import time
import wave
import urllib.request
from collections import deque
from datetime import datetime

OUTBOX = os.path.expanduser(os.getenv("SGH_OUTBOX_DIR", "~/voice-outbox"))
HUB_TOKEN_FILE = os.path.expanduser(os.getenv("SGH_HUB_TOKEN_FILE", "~/voice-hub/token.txt"))
STT_URL = "http://127.0.0.1:8900/stt"
HUD_TEXT_URL = "http://127.0.0.1:8765/text"
SAVE_TRANSCRIPTS = False

TARGET_SR = 16000
RMS_THRESHOLD = 0.02       # speech if frame RMS above this
START_BLOCKS = 3           # consecutive loud blocks to start (~0.2s)
END_SILENCE_S = 1.4        # silence this long ends the utterance
PARTIAL_EVERY_S = 1.8      # re-run STT on the growing buffer this often
MIN_UTT_S = 0.7
MAX_UTT_S = 25.0
HUD_TAIL_CHARS = 26        # show the newest part of the partial text

def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def hub_token():
    with open(HUB_TOKEN_FILE, encoding="utf-8") as f:
        token = f.read().strip()
    if not token or not token.isascii() or not token.isprintable():
        raise ValueError("invalid hub credential")
    return token


def to_16k(samples, sr):
    if sr == TARGET_SR:
        return samples.astype(np.float32)
    g = np.gcd(sr, TARGET_SR)
    return resample_poly(samples, TARGET_SR // g, sr // g).astype(np.float32)


def wav_bytes(samples16k):
    pcm = np.clip(samples16k, -1.0, 1.0)
    pcm = (pcm * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TARGET_SR)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def stt(samples16k, timeout=90):
    data = wav_bytes(samples16k)
    req = urllib.request.Request(
        STT_URL, data=data, method="POST",
        headers={"X-Hub-Token": hub_token(), "Content-Type": "audio/wav"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", errors="replace").strip()
    try:
        obj = json.loads(body)
        if isinstance(obj, dict):
            return str(obj.get("text", "")).strip()
    except Exception:
        pass
    return body


def hud_text(text):
    data = json.dumps({"text": text}).encode("utf-8")
    req = urllib.request.Request(
        HUD_TEXT_URL, data=data, method="POST",
        headers={"X-Hub-Token": hub_token(), "Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            resp.read()
    except Exception:
        log("processing failed")


def hud_tail(text):
    if len(text) > HUD_TAIL_CHARS:
        return "..." + text[-HUD_TAIL_CHARS:]
    return text


def pick_mic():
    devs = sd.query_devices()

    def find(pred):
        for i, d in enumerate(devs):
            if d["max_input_channels"] > 0 and pred(d["name"]):
                return i, d["name"]
        return None

    want = os.environ.get("VOICE_LOOP_MIC", "").strip()
    if want:
        hit = find(lambda n: want in n)
        if hit:
            return hit
        return None, None
    # Prefer a USB mic (what the user plugs in for this), then the Realtek jack.
    hit = find(lambda n: "USB" in n and ("Mic" in n or "マイク" in n))
    if hit:
        return hit
    hit = find(lambda n: "Realtek" in n and ("Mic" in n or "マイク" in n))
    if hit:
        return hit
    for i, d in enumerate(devs):
        if d["max_input_channels"] <= 0:
            continue
        name = d["name"]
        if "ミキサー" not in name and "Stereo" not in name and "Steam" not in name:
            return i, name
    return None, None


def finalize(samples16k, peak):
    try:
        text = stt(samples16k, timeout=120)
    except Exception:
        log("processing failed")
        return
    text = text.strip()
    log("final recognition complete")
    if len(text) < 2:
        return
    if SAVE_TRANSCRIPTS:
        os.makedirs(OUTBOX, mode=0o700, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out = os.path.join(OUTBOX, stamp + ".json")
        with os.fdopen(os.open(out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                       "w", encoding="utf-8") as f:
            json.dump({"ts": stamp, "text": text}, f, ensure_ascii=False)
        log("transcript saved")
    hud_text(hud_tail(text))
    time.sleep(1.6)
    hud_text("考え中...")


def run_levels():
    idx, name = pick_mic()
    if idx is None:
        raise SystemExit("no mic device found")
    dev = sd.query_devices(idx)
    sr = int(dev["default_samplerate"])
    print(f"samplerate: {sr}", flush=True)
    vals = []
    def cb(indata, frames, t, status):
        vals.append(float(np.sqrt(np.mean(indata[:, 0] ** 2))))
    with sd.InputStream(device=idx, channels=1, samplerate=sr,
                        blocksize=1024, callback=cb):
        time.sleep(5)
    print(f"blocks={len(vals)} max_rms={max(vals):.4f} mean={np.mean(vals):.4f}",
          flush=True)


def run_inject(path):
    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        raw = w.readframes(w.getnframes())
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch)[:, 0]
    a16 = to_16k(a, sr)
    log("WAV input")
    mid = a16[: int(len(a16) * 0.6)]
    try:
        p = stt(mid, timeout=120)
        log("partial recognition complete")
        if p:
            hud_text(hud_tail(p))
            time.sleep(1.5)
    except Exception:
        log("processing failed")
    finalize(a16, 1.0)


JOBS = queue.Queue(maxsize=4)
DROPPED = 0


def submit_job(job):
    global DROPPED
    try:
        JOBS.put_nowait(job)
    except queue.Full:
        try:
            JOBS.get_nowait()
        except queue.Empty:
            pass  # The worker drained it first.
        else:
            JOBS.task_done()
            DROPPED += 1
            log(f"audio jobs dropped: {DROPPED}")
        JOBS.put_nowait(job)



WORKER_BUSY = {"flag": False}


def worker():
    while True:
        kind, payload = JOBS.get()
        WORKER_BUSY["flag"] = True
        try:
            if kind == "partial":
                p = stt(payload, timeout=60)
                if p:
                    log("partial recognition complete")
                    hud_text(hud_tail(p))
            elif kind == "final":
                samples, peak = payload
                finalize(samples, peak)
        except Exception:
            log("processing failed")
        WORKER_BUSY["flag"] = False
        JOBS.task_done()


def run_daemon():
    idx, name = pick_mic()
    if idx is None:
        log("no mic device found")
        return
    dev = sd.query_devices(idx)
    sr = int(dev["default_samplerate"])
    log("microphone selected")
    threading.Thread(target=worker, daemon=True).start()
    block = 1024
    pre = deque(maxlen=int(sr * 0.5 / block) + 1)
    state = {"mode": "idle", "buf": [], "loud": 0, "silence": 0.0,
             "last_partial": 0.0, "peak": 0.0}

    def process(indata):
        samples = indata[:, 0].copy()
        rms = float(np.sqrt(np.mean(samples ** 2)))
        if state["mode"] == "idle":
            pre.append(samples)
            if rms > RMS_THRESHOLD:
                state["loud"] += 1
                if state["loud"] >= START_BLOCKS:
                    state["mode"] = "rec"
                    state["buf"] = list(pre)
                    state["silence"] = 0.0
                    state["peak"] = rms
                    state["last_partial"] = time.time()
                    log("speech start")
            else:
                state["loud"] = 0
            return
        # recording
        state["buf"].append(samples)
        state["peak"] = max(state["peak"], rms)
        dur = sum(len(b) for b in state["buf"]) / sr
        if rms > RMS_THRESHOLD:
            state["silence"] = 0.0
        else:
            state["silence"] += len(samples) / sr
        now = time.time()
        if (not WORKER_BUSY["flag"] and dur >= 0.8
                and now - state["last_partial"] >= PARTIAL_EVERY_S
                and state["silence"] < END_SILENCE_S):
            state["last_partial"] = now
            snap = np.concatenate(state["buf"])
            submit_job(("partial", to_16k(snap, sr)))
        if state["silence"] >= END_SILENCE_S or dur >= MAX_UTT_S:
            snap = np.concatenate(state["buf"])
            peak = state["peak"]
            state["mode"] = "idle"
            state["buf"] = []
            state["loud"] = 0
            state["silence"] = 0.0
            if len(snap) / sr >= MIN_UTT_S:
                submit_job(("final", (to_16k(snap, sr), peak)))
            else:
                log("utterance too short, dropped")

    def cb(indata, frames, t, status):
        if status:
            log("stream warning")
        process(indata)

    log("voice loop listening...")
    with sd.InputStream(device=idx, channels=1, samplerate=sr,
                        blocksize=block, callback=cb):
        while True:
            time.sleep(1)


def main():
    global SAVE_TRANSCRIPTS, np, sd, resample_poly
    parser = argparse.ArgumentParser(allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--listen", action="store_true")
    mode.add_argument("--inject", metavar="WAV")
    parser.add_argument("--levels", action="store_true")
    parser.add_argument("--save-transcripts", action="store_true")
    args = parser.parse_args()
    if args.levels and not args.listen:
        parser.error("--levels requires --listen")
    if not args.listen and not args.inject:
        parser.print_help()
        return
    try:
        hub_token()
    except (OSError, ValueError):
        parser.error("hub credential unavailable")
    SAVE_TRANSCRIPTS = args.save_transcripts
    import numpy as np
    from scipy.signal import resample_poly
    if args.listen:
        import sounddevice as sd
        if args.levels:
            run_levels()
        else:
            run_daemon()
    else:
        run_inject(args.inject)


if __name__ == "__main__":
    main()
