#!/usr/bin/env python3
"""LKEY ORGAN :: LKEY SENTINEL (monitors gaming rig health, warns before crashes, logs system state)

TAGS: gaming, crash-prevention, log-recording, network, secrets, shell, writes-files
TESTS: --selftest
"""

# ==========================================
# 🛡️ LKEY SENTINEL v1.0 — the featherweight Beta
# ==========================================
# PURPOSE: keep a powerful-but-unstable gaming rig ALIVE longer by watching
# for the danger signs that precede a crash, warning BEFORE it happens, and
# recording a black-box log of the machine's state at the moment of trouble.
#
# It is deliberately tiny: no GUI, no AI model in RAM, no background git.
# It sips telemetry on a slow timer and otherwise sleeps. Footprint is a
# few MB — it will not compete with her games for resources.
#
#   python lkey_sentinel.py              -> watch, warn, log (console)
#   python lkey_sentinel.py --tray       -> run quietly in the system tray
#   python lkey_sentinel.py --once       -> single snapshot + exit
#   python lkey_sentinel.py --selftest   -> the offline poles: the beat and the guarded loop
#
# Thresholds are conservative and tunable via app/data/sentinel.json.
# Everything is READ-ONLY toward the system: it observes, it never throttles
# or kills anything. It cannot fix hardware faults (power/thermal/RAM) —
# it gives you EARLY WARNING and a BLACK BOX so the real cause is visible.
# ==========================================

import json
import os
try:
    from sentinel_fixes import fix_hint
except Exception:
    def fix_hint(x): return ""  # graceful if module missing
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CFG = ROOT / "app" / "data" / "sentinel.json"
BLACKBOX = ROOT / "app" / "data" / "sentinel_blackbox.log"
CRASHLOG = ROOT / "app" / "data" / "sentinel_crashes.log"           # plain English
CRASHDEBUG = ROOT / "app" / "data" / "sentinel_crash_debug.log"     # long-form for debugging

# Telegram alerting: reads .env (same keys the Alpha uses) OR sentinel.json.
# Optional — absent keys simply disable remote alerts, local watch continues.
def _load_telegram():
    tok = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    envf = ROOT / ".env"
    if (not tok or not chat) and envf.exists():
        try:
            for line in envf.read_text(encoding="utf-8").splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.split("=", 1)
                    k, v = k.strip(), v.strip().strip('"').strip("'")
                    if k == "TELEGRAM_BOT_TOKEN" and not tok: tok = v
                    if k == "TELEGRAM_CHAT_ID" and not chat: chat = v
        except OSError:
            pass
    return tok, chat


def machine_label():
    """Friendly machine name for alerts: SENTINEL_MACHINE_NAME from .env if set,
    else the computer's hostname. Lets you tell WHICH machine an alert is from."""
    import os, socket
    name = os.environ.get("SENTINEL_MACHINE_NAME", "").strip()
    if not name:
        # also check the .env file directly (same pattern the token uses)
        try:
            envf = ROOT / ".env"
            if envf.exists():
                for line in envf.read_text(encoding="utf-8").splitlines():
                    if line.strip().startswith("SENTINEL_MACHINE_NAME"):
                        name = line.split("=", 1)[1].strip()
                        break
        except Exception:
            pass
    return name or socket.gethostname()


def send_telegram(text):
    tok, chat = _load_telegram()
    if not tok or not chat:
        return False
    try:
        import urllib.request, urllib.parse
        url = f"https://api.telegram.org/bot{tok}/sendMessage"
        data = urllib.parse.urlencode(
            {"chat_id": chat, "text": text}).encode()
        urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=8)
        return True
    except Exception:
        return False

_SAFETY_TEXT = """📸 ABOUT THIS FOLDER — read once, stay safe

Screenshots capture EVERYTHING visible on screen — including passwords,
API keys, private messages, and banking details if they were open.

Before sharing any capture (Telegram, Discord, email, forums):
  1. Look at it first. Zoom in. Check every corner.
  2. Crop or redact anything sensitive.
  3. Delete captures you no longer need — this folder is not a vault.

If a secret does leak in a shared image, treat it as exposed:
rotate or replace that key/password immediately.

— Lkey keeps you safer than anything else. That includes from ourselves.
"""

def _drop_safety_note(d):
    """[SNAP-SAFETY] Self-documenting folder: one educational note, written once."""
    try:
        n = Path(d) / "_SAFETY_NOTE.txt"
        if not n.exists():
            n.write_text(_SAFETY_TEXT, encoding="utf-8")
    except Exception:
        pass


def send_telegram_photo(path, caption=""):
    """[EYES-V2] Send an image to Telegram. Same philosophy as send_telegram:
    stdlib-only multipart, silent skip when unconfigured, never raises."""
    tok, chat = _load_telegram()
    if not tok or not chat:
        return False
    try:
        import urllib.request, uuid
        data = Path(path).read_bytes()
        b = uuid.uuid4().hex
        body = b"".join([
            f"--{b}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat}\r\n".encode(),
            f"--{b}\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n{caption[:1000]}\r\n".encode(),
            f"--{b}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{Path(path).name}\"\r\n"
            f"Content-Type: image/png\r\n\r\n".encode(), data, b"\r\n".encode(),
            f"--{b}--\r\n".encode()])
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{tok}/sendPhoto", data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={b}"})
        urllib.request.urlopen(req, timeout=20)
        return True
    except Exception:
        return False


DEFAULTS = {
    "poll_seconds": 5,          # slow + gentle; raise to 10 for even less load
    "gpu_temp_warn": 83,        # °C — 5090 throttles ~83-88; warn before that
    "cpu_temp_warn": 90,        # °C
    "ram_percent_warn": 92,     # % — approaching exhaustion
    "vram_percent_warn": 94,    # % — VRAM pressure precedes many game crashes
    "sustain_samples": 3,       # consecutive readings a condition must hold before an alert may speak
    "history_ring": 12,         # keep last N samples in the black box on alert
    "beacon_animate": True,    # tray orb breathes; False = static colour, no blink EVER
    "event_flash_seconds": 6,   # how long the blue "event logged" flash holds
    "panel_mode": "dark",       # Panel skin: dark | glass (Glass Engine) — click the Panel orb to cycle
    # [A2 HONEST DANGER] red only for what precedes failure; full RAM/VRAM is "busy", not danger
    "commit_danger_pct": 95,    # % of Windows' commit limit in use (what actually makes programs fail)
    "busy_margin": 3,           # RAM/VRAM amber only above this PC's own 95th percentile + this many points
    "baseline_min_samples": 2000,  # ~3 h of 5 s readings before the PC's own normal is trusted
    "alert_reminder_seconds": 3600,  # one reminder per episode at most, after this long
    # [A3 HEAT] no-driver heat signals (Windows performance counters)
    "heat_throttle_min": 1,     # % Passive Limit below 100 by at least this = Windows cooling the CPU = red
    "slow_busy_pct": 85,        # busy at least this ...
    "slow_perf_pct": 85,        # ... while running under this % of rated speed ...
    "slow_load_samples": 12,    # ... for 60 s = amber "slowing under load"
    # [1.10 AUTO UPDATE] change both with one click: tray "Auto updates" tick or the Panel button
    "auto_update": True,
    "start_with_windows": True, # [1.12 ONE START] Sentinel owns exactly one login entry        # check for a newer SIGNED Sentinel by itself
    "auto_update_hours": 24,    # how often the automatic check runs
}


def save_setting(cfg, key, value):
    """[1.10 EASY SETTINGS] change one setting, keep every other choice the user made."""
    cfg[key] = value
    try:
        cur = {}
        try:
            cur = json.loads(CFG.read_text(encoding="utf-8"))
        except Exception:
            pass
        cur[key] = value
        CFG.parent.mkdir(parents=True, exist_ok=True)
        CFG.write_text(json.dumps(cur, indent=2), encoding="utf-8")
        return True
    except OSError:
        return False


_QUIET_UPDATE = ("current", "offline", "no_release", "no_key", "busy")


def auto_update_round(cfg, check=None, log=None):
    """[1.10 AUTO UPDATE] one automatic round. Off = does nothing. Uses the SAME signed
    updater as the Check button (signature, sizes, hashes, staged, applied next start).
    Nothing new / offline = silent; anything else goes to app/data/update_log.txt."""
    if not cfg.get("auto_update", True):
        return "off"
    msgs = []
    try:
        if check is None:
            import sentinel_updater as _su
            check = _su.check_for_updates
            if hasattr(_su, "_log"):          # [1.12.1] updater 2.1+ logs every line itself
                msgs = None
        status = str(check(notify=(msgs.append if msgs is not None else (lambda m: None)), apply=True))
    except Exception as e:
        status, msgs = "error", [f"Auto update check failed: {e}"]
    if status not in _QUIET_UPDATE and msgs:
        log = log or (CFG.parent / "update_log.txt")
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, "a", encoding="utf-8") as f:
                for m in msgs:
                    f.write(f"{datetime.now():%Y-%m-%d %H:%M} {m}\n")
        except OSError:
            pass
    return status


def _auto_update_loop(cfg, first_wait=90):
    """Runs for the life of the app; reads the on/off switch every round."""
    time.sleep(first_wait)
    while True:
        auto_update_round(cfg)
        try:
            hrs = max(1.0, float(cfg.get("auto_update_hours", 24)))
        except (TypeError, ValueError):
            hrs = 24.0                   # a typo in the settings never stops the updates
        time.sleep(hrs * 3600)


def load_cfg():
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CFG.read_text(encoding="utf-8")))
    except (FileNotFoundError, json.JSONDecodeError):
        CFG.parent.mkdir(parents=True, exist_ok=True)
        try:
            CFG.write_text(json.dumps(DEFAULTS, indent=2), encoding="utf-8")
        except OSError:
            pass
    return cfg


def sample():
    """One lightweight reading. Degrades gracefully if a sensor is absent."""
    s = {"t": datetime.now().strftime("%H:%M:%S")}
    try:
        import psutil
        s["cpu"] = psutil.cpu_percent(interval=None)
        vm = psutil.virtual_memory()
        s["ram"] = vm.percent
        s["ram_used_gb"] = round(vm.used / 1e9, 1)
        temps = getattr(psutil, "sensors_temperatures", lambda: {})() or {}
        cpu_t = None
        for key in ("coretemp", "k10temp", "acpitz"):
            if key in temps and temps[key]:
                cpu_t = max(x.current for x in temps[key])
                break
        s["cpu_temp"] = cpu_t
    except Exception as e:
        s["err_psutil"] = str(e)
    # GPU via NVML if available (nvidia-ml-py / pynvml) — 5090 friendly
    try:
        import pynvml
        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        s["gpu_temp"] = pynvml.nvmlDeviceGetTemperature(h, pynvml.NVML_TEMPERATURE_GPU)
        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
        s["vram"] = round(mem.used / mem.total * 100, 1)
        s["vram_used_gb"] = round(mem.used / 1e9, 1)
        s["vram_total_gb"] = round(mem.total / 1e9, 1)
        util = pynvml.nvmlDeviceGetUtilizationRates(h)
        s["gpu_load"] = util.gpu
        pynvml.nvmlShutdown()
    except Exception:
        pass  # no NVML -> GPU fields simply absent; CPU/RAM watch still works
    c = commit_reading()                  # [A2 HONEST DANGER] Windows only; absent elsewhere
    s.update(_pdh().read())               # [A3 HEAT] no-admin, no-driver throttle signals (Windows)
    if c:
        s["commit"], s["commit_gb"], s["commit_limit_gb"] = c
    _flight_record(s)
    return s


def _win_exe(name):
    """[PG1] Full path under %SystemRoot%: a program started by bare name could be a look-alike dropped in the
    current folder or early on PATH (Bandit B607, Dec 8)."""
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), name) if os.name == "nt" else name


def _sys_exe(*parts):
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", *parts) if os.name == "nt" else parts[-1]


def commit_reading():
    """[A2 HONEST DANGER] Windows commit charge against the commit limit, from psapi GetPerformanceInfo
    (PERFORMANCE_INFORMATION: CommitTotal = pages currently committed; CommitLimit = pages that can be
    committed without growing the paging file; both in pages of PageSize bytes). Programs fail for memory
    when commit hits the limit, so this, not RAM %, is the danger signal. -> (pct, used_gb, limit_gb) or None."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _PI(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("CommitTotal", ctypes.c_size_t),
                        ("CommitLimit", ctypes.c_size_t), ("CommitPeak", ctypes.c_size_t),
                        ("PhysicalTotal", ctypes.c_size_t), ("PhysicalAvailable", ctypes.c_size_t),
                        ("SystemCache", ctypes.c_size_t), ("KernelTotal", ctypes.c_size_t),
                        ("KernelPaged", ctypes.c_size_t), ("KernelNonpaged", ctypes.c_size_t),
                        ("PageSize", ctypes.c_size_t), ("HandleCount", wintypes.DWORD),
                        ("ProcessCount", wintypes.DWORD), ("ThreadCount", wintypes.DWORD)]
        pi = _PI()
        pi.cb = ctypes.sizeof(_PI)
        if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb) or not pi.CommitLimit:
            return None
        ps = pi.PageSize or 4096
        gib = float(1 << 30)   # Task Manager's "GB" are GiB (1024^3): match it, so the numbers agree on screen
        return (round(pi.CommitTotal / pi.CommitLimit * 100, 1),
                round(pi.CommitTotal * ps / gib, 1), round(pi.CommitLimit * ps / gib, 1))
    except Exception:  # noqa: BLE001 -- a missing reading never stops the watch
        return None


class _PdhValue(__import__("ctypes").Structure):
    _fields_ = [("CStatus", __import__("ctypes").c_ulong), ("d", __import__("ctypes").c_double)]


class _PdhItem(__import__("ctypes").Structure):
    _fields_ = [("name", __import__("ctypes").c_wchar_p), ("v", _PdhValue)]


class PdhReader:
    """[A3 HEAT] Windows performance counters through pdh.dll (ctypes): no admin, no kernel driver, no
    PowerShell process. A security tool must never ship a vulnerable driver (WinRing0, CVE-2020-14979), so
    Sentinel reads only what Windows already exposes safely:
      cpu_perf       \\Processor Information(_Total)\\% Processor Performance (speed vs rated; >100 = turbo)
      passive_limit  \\Thermal Zone Information(*)\\% Passive Limit (under 100 = Windows slowing the CPU for heat)
      zone_temp      \\Thermal Zone Information(*)\\Temperature (a BOARD zone, often static: logged, never alarmed)
    Off Windows, or if a counter is missing, the key is simply absent."""
    PATHS = {"cpu_perf": "\\Processor Information(_Total)\\% Processor Performance",
             "zone_k": "\\Thermal Zone Information(*)\\Temperature",
             "passive": "\\Thermal Zone Information(*)\\% Passive Limit"}
    FMT = 0x00000200 | 0x00008000         # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100 (turbo goes past 100)
    MORE_DATA = 0x800007D2

    def __init__(self):
        self.ok, self.q, self.c = False, None, {}
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes
            self.ct, self.pdh = ctypes, ctypes.windll.pdh
            q = wintypes.HANDLE()
            if self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0:
                return
            self.q = q
            for k, path in self.PATHS.items():
                h = wintypes.HANDLE()
                if self.pdh.PdhAddEnglishCounterW(q, path, 0, ctypes.byref(h)) == 0:
                    self.c[k] = h
            self.pdh.PdhCollectQueryData(q)   # rate counters need a first sample
            self.ok = bool(self.c)
        except Exception:  # noqa: BLE001 -- a missing reading never stops the watch
            self.ok = False

    def _values(self, h):
        ct = self.ct
        size, n = ct.c_ulong(0), ct.c_ulong(0)
        r = self.pdh.PdhGetFormattedCounterArrayW(h, self.FMT, ct.byref(size), ct.byref(n), None)
        if (r & 0xFFFFFFFF) != self.MORE_DATA or not size.value:
            return []
        buf = (ct.c_byte * size.value)()
        if self.pdh.PdhGetFormattedCounterArrayW(h, self.FMT, ct.byref(size), ct.byref(n), buf) != 0:
            return []
        items = ct.cast(buf, ct.POINTER(_PdhItem * n.value)).contents
        return [it.v.d for it in items if it.v.CStatus in (0, 1)        # valid / new data only
                and it.v.d == it.v.d and abs(it.v.d) < 1e9]                # never NaN or absurd (cold review)

    def read(self):
        out = {}
        if not self.ok:
            return out
        try:
            if self.pdh.PdhCollectQueryData(self.q) != 0:
                return out
            for k, h in self.c.items():
                vals = self._values(h)
                if not vals:
                    continue
                if k == "cpu_perf":
                    out["cpu_perf"] = round(vals[0], 1)
                elif k == "zone_k":
                    out["zone_temp"] = round(max(vals) - 273.15, 1)
                else:
                    out["passive_limit"] = round(min(vals), 1)
        except Exception:  # noqa: BLE001
            pass
        return out


_PDH_ONE = []


def _pdh():
    if not _PDH_ONE:
        _PDH_ONE.append(PdhReader())
    return _PDH_ONE[0]


class Baseline:
    """[A2 HONEST DANGER] This PC's own normal for a 0-100 % reading: a 101-bin histogram, decayed by
    6/7 once a day (about a week of memory), saved every 10 min. Tiny and cheap: no history kept."""
    METRICS = ("ram", "vram")

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.h = {m: [0.0] * 101 for m in self.METRICS}
        self.day = datetime.now().strftime("%Y-%m-%d")
        self.saved_at = time.time()   # first save after 10 min, never at start-up
        try:
            d = json.loads(self.path.read_text(encoding="utf-8")) if self.path else {}
            for m in self.METRICS:
                if isinstance(d.get(m), list) and len(d[m]) == 101:
                    self.h[m] = [float(x) for x in d[m]]
            self.day = d.get("day", self.day)
        except Exception:  # noqa: BLE001 -- no file or a bad one = start fresh
            pass

    def add(self, s, today=None):
        today = today or datetime.now().strftime("%Y-%m-%d")
        if today != self.day:
            for m in self.METRICS:
                self.h[m] = [x * 6 / 7 for x in self.h[m]]
            self.day = today
        for m in self.METRICS:
            v = s.get(m)
            if isinstance(v, (int, float)):
                self.h[m][max(0, min(100, int(v)))] += 1

    def count(self, m):
        return sum(self.h[m])

    def p95(self, m, min_n):
        n = self.count(m)
        if n < min_n:
            return None
        run = 0.0
        for i, x in enumerate(self.h[m]):
            run += x
            if run >= 0.95 * n:
                return float(i)
        return 100.0

    def maybe_save(self, now=None, every=600):
        now = now or time.time()
        if not self.path or now - self.saved_at < every:
            return False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(dict(self.h, day=self.day)), encoding="utf-8")
            os.replace(tmp, self.path)
            self.saved_at = now
            return True
        except OSError:
            return False


class AlertGate:
    """[A2 HONEST DANGER] One alert per episode. A condition (keyed by its first word: RAM, VRAM, Commit,
    GPU, CPU) speaks when it starts, may remind ONCE after alert_reminder_seconds, and is forgotten when it
    clears. -> decide() returns (danger alerts to speak, busy alerts to note)."""

    def __init__(self, reminder=3600):
        self.reminder = reminder
        self.active = {}
        self.counts = {"danger": 0, "busy": 0}

    def decide(self, alerts, now):
        speak, note, seen = [], [], set()
        for lvl, msg in alerts:
            key = msg.split()[0]
            seen.add(key)
            ep = self.active.get(key)
            if ep is None:
                self.active[key] = {"first": now, "reminded": False}
                (speak if lvl == "DANGER" else note).append((lvl, msg))
                self.counts["danger" if lvl == "DANGER" else "busy"] += 1
            elif not ep["reminded"] and now - ep["first"] >= self.reminder:
                ep["reminded"] = True
                (speak if lvl == "DANGER" else note).append((lvl, msg + " (still, after %d min)" % (self.reminder // 60)))
        for key in list(self.active):
            if key not in seen:
                del self.active[key]
        return speak, note


def _busy_note(note, state):
    """[A2] One quiet line per busy episode in sentinel_busy.log (no ping, no pop-up, no black box)."""
    try:
        BUSY_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(BUSY_LOG, "a", encoding="utf-8") as f:
            for lvl, msg in note:
                f.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {lvl} {msg} | {state}\n")
    except OSError:
        pass


FLIGHT_LOG = ROOT / "app" / "data" / "sentinel_readings.csv"
BASELINE_FILE = ROOT / "app" / "data" / "sentinel_baseline.json"
BUSY_LOG = ROOT / "app" / "data" / "sentinel_busy.log"
_FLIGHT_KEYS = ["t", "cpu", "cpu_temp", "ram", "ram_used_gb",
                "gpu_temp", "gpu_load", "vram", "vram_used_gb", "commit",
                "cpu_perf", "passive_limit", "zone_temp"]
_FLIGHT_HEADER_OK = [False]


def _flight_record(s):
    """Continuous flight recorder — EVERY sample lands here, alert or not.
    The next 'it lied' gets settled by history, not theories. ~5MB rotation."""
    try:
        FLIGHT_LOG.parent.mkdir(parents=True, exist_ok=True)
        if FLIGHT_LOG.exists() and FLIGHT_LOG.stat().st_size > 5_000_000:
            FLIGHT_LOG.replace(FLIGHT_LOG.with_suffix(".csv.1"))
        if not _FLIGHT_HEADER_OK[0] and FLIGHT_LOG.exists():
            # [A2] a new column must never land under an old header: rotate once if the header differs
            with open(FLIGHT_LOG, encoding="utf-8") as f:
                head = f.readline().strip()
            if head != "date," + ",".join(_FLIGHT_KEYS):
                FLIGHT_LOG.replace(FLIGHT_LOG.with_suffix(".csv.1"))
        _FLIGHT_HEADER_OK[0] = True
        fresh = not FLIGHT_LOG.exists()
        with open(FLIGHT_LOG, "a", encoding="utf-8", newline="") as f:
            if fresh:
                f.write("date," + ",".join(_FLIGHT_KEYS) + "\n")
            f.write(datetime.now().strftime("%Y-%m-%d") + "," +
                    ",".join(str(s.get(k, "")) for k in _FLIGHT_KEYS) + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------
# [v470t BEAT] The heartbeat: proof the watch is turning (T3, step 1b).
# Jul 28 2026 cost two days of no readings under a green orb. So the watch
# writes one small file every HEARTBEAT_EVERY seconds from INSIDE its loop:
# a loop that stops, hangs or dies stops the beat too, and Lkey's
# sentinel_watch (WSL, every 15 min) says so out loud. The file is
# %LOCALAPPDATA%\Lkey\Sentinel\heartbeat.json: outside OneDrive (a beat
# every 30 s never syncs), and the same place whichever folder the kit runs
# from. It holds no secrets: times, counts, the running code's md5, and a
# fault's type and first words, with anything shaped like a key hidden.
# ---------------------------------------------------------------
import re as _re
import threading as _threading

HEARTBEAT_EVERY = 30          # seconds between beats; the loop itself polls every few seconds
_BEAT_LOCK = _threading.Lock()
_BEAT = {"started": None, "passes": 0, "restarts": 0, "last_error": "", "last_error_at": 0.0,
         "at": 0.0, "state": None}
_KEYISH = _re.compile(r"\d{6,12}:[A-Za-z0-9_-]{30,}|[A-Za-z0-9_-]{32,}")


def _hide_keys(text):
    """Anything shaped like a key or a token, hidden: a fault's words can carry one (a URL, say)."""
    return _KEYISH.sub("[hidden]", str(text))


def _code_print():
    """md5 (first 8) of the code that is running, read once at start, before a staged update can swap
    the file on disk: the beat says WHICH code beats."""
    try:
        import hashlib
        return hashlib.md5(Path(__file__).read_bytes(), usedforsecurity=False).hexdigest()[:8]
    except Exception:  # noqa: BLE001
        return "?"


def _kit_version():
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip()[:20] or "?"
    except Exception:  # noqa: BLE001
        return "?"


_BEAT["code"], _BEAT["version"] = _code_print(), _kit_version()


def beat_path():
    """Where the beat lives: LOCALAPPDATA/Lkey/Sentinel/heartbeat.json. On Windows without the
    variable, ~/AppData/Local stands in; anywhere else without it, app/data."""
    base = os.environ.get("LOCALAPPDATA")
    if not base and os.name == "nt":
        base = os.path.join(os.path.expanduser("~"), "AppData", "Local")
    if base:
        return Path(base) / "Lkey" / "Sentinel" / "heartbeat.json"
    return ROOT / "app" / "data" / "sentinel_heartbeat.json"


def beat(state="watching", fault=None, force=False):
    """Write the beat. state: watching, restarting or stopped. fault: what stopped the watch (it is
    counted as a restart). A watching beat comes at most every HEARTBEAT_EVERY s; a forced beat, a
    fault or a new state is written at once. Atomic: a reader never sees half a file. Never raises;
    -> True when written."""
    try:
        with _BEAT_LOCK:
            now = time.time()
            if fault is not None:
                _BEAT["restarts"] += 1
                _BEAT["last_error"] = _hide_keys("%s: %s" % (type(fault).__name__, fault))[:160]
                _BEAT["last_error_at"] = now
            if _BEAT["started"] is None:
                _BEAT["started"] = now
            if (not force and fault is None and state == _BEAT["state"]
                    and now - _BEAT["at"] < HEARTBEAT_EVERY):
                return False
            rec = {"who": "lkey_sentinel", "state": state, "ts": round(now, 1),
                   "local": datetime.now().astimezone().isoformat(timespec="seconds"),
                   "pid": os.getpid(), "started": round(_BEAT["started"], 1),
                   "passes": _BEAT["passes"], "restarts": _BEAT["restarts"],
                   "last_error": _BEAT["last_error"], "last_error_at": round(_BEAT["last_error_at"], 1),
                   "every": HEARTBEAT_EVERY, "code": _BEAT["code"], "version": _BEAT["version"]}
            p = beat_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(json.dumps(rec), encoding="utf-8")
            os.replace(tmp, p)
            changed = state != _BEAT["state"] or fault is not None
            _BEAT["at"], _BEAT["state"] = now, state
        if changed:                         # [1.9.5 I22] outside the lock: the life log never holds the beat up
            life_log(state, error=rec["last_error"] if fault is not None else "",
                     passes=rec["passes"], restarts=rec["restarts"])
        return True
    except Exception:  # noqa: BLE001 -- a beat that can't be written must never stop the watch
        return False


# ---------------------------------------------------------------
# [1.9.5 I22] The life log: WHY Sentinel stopped, kept. Dec 8 2026 04:17 Sentinel went silent and the
# heartbeat (which overwrites itself) could not say why. Every start, state change, fault, crash, hang
# and exit lands here as one line, beside the beat (LOCALAPPDATA/Lkey/Sentinel/life.log), ~200 KB then
# one rotation. Keys hidden; never raises.
# ---------------------------------------------------------------
LIFE_CAP = 200_000


def life_path():
    return beat_path().with_name("life.log")


def life_log(event, **kv):
    try:
        p = life_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > LIFE_CAP:
            os.replace(p, p.with_name("life.log.1"))
        bits = " ".join("%s=%s" % (k, _hide_keys(v).replace("\n", " | ")[:600]) for k, v in kv.items() if v != "")
        line = "%s pid=%d v=%s code=%s %s %s\n" % (datetime.now().astimezone().isoformat(timespec="seconds"),
                                                     os.getpid(), _BEAT.get("version"), _BEAT.get("code"),
                                                     event, bits)
        with open(p, "a", encoding="utf-8") as f:
            f.write(line)
        return True
    except Exception:  # noqa: BLE001 -- the log must never stop Sentinel
        return False


def _all_stacks(limit=12):
    """Where every thread is right now: the one fact a hang needs."""
    import traceback
    names = {t.ident: t.name for t in _threading.enumerate()}
    out = []
    for tid, frame in sys._current_frames().items():
        st = traceback.format_stack(frame)[-limit:]
        out.append("[%s] %s" % (names.get(tid, tid), " <- ".join(x.strip().replace("\n", " ") for x in reversed(st))))
    return " || ".join(out)


def install_crash_hooks():
    """[1.9.5 I22] An uncaught crash in any thread, and the process exit, are written down."""
    import atexit
    import traceback
    old = sys.excepthook

    def _hook(t, e, tb):
        life_log("crash", error="%s: %s" % (t.__name__, e), where=" <- ".join(
            x.strip().replace("\n", " ") for x in reversed(traceback.format_tb(tb)[-8:])))
        try:
            old(t, e, tb)
        except Exception:  # noqa: BLE001
            pass
    sys.excepthook = _hook

    def _thook(a):
        life_log("thread_crash", thread=getattr(a.thread, "name", "?"),
                 error="%s: %s" % (a.exc_type.__name__, a.exc_value), where=" <- ".join(
                     x.strip().replace("\n", " ") for x in reversed(traceback.format_tb(a.exc_traceback)[-8:])))
    _threading.excepthook = _thook
    atexit.register(lambda: life_log("exit", last_state=_BEAT.get("state"), passes=_BEAT.get("passes")))


# ---------------------------------------------------------------
# [1.9.5 HANG GUARD] A watch that FREEZES (a driver call that never returns) is not a crash, so the
# supervisor never sees it: the beat goes quiet, the orb stays green, and the single-instance mutex
# blocks every relaunch. Likely what happened Dec 8 04:17-07:27. A small thread checks that passes
# keep coming; after HANG_AFTER s without one it writes where every thread was stuck, marks the beat
# "hung" and ends the process, so the mutex frees and the watchdog (or the next login) starts a fresh
# Sentinel. A PC that slept is recognised (the guard's own tick jumps) and is not called a hang.
# ---------------------------------------------------------------
HANG_AFTER = 180
HANG_TICK = 30


def hang_guard(steps=None, clock=time.time, nap=None, die=None, hang_after=None, tick=None):
    """-> "stopped" | "hung" | "ok" (after `steps` checks, for the poles). Runs forever in Sentinel."""
    nap = nap or time.sleep
    die = die or (lambda code: os._exit(code))
    hang_after = hang_after or HANG_AFTER
    tick = tick or HANG_TICK
    last_tick = clock()
    done = 0
    while steps is None or done < steps:
        done += 1
        nap(tick)
        now = clock()
        slept = now - last_tick > 3 * tick
        last_tick = now
        if _BEAT.get("state") == "stopped":
            return "stopped"
        if slept:                                     # sleep, hibernate or a starved process: rebase, no verdict
            _BEAT["alive_at"] = now
            continue
        alive = max(_BEAT.get("last_pass_at") or 0, _BEAT.get("alive_at") or 0) or now
        if now - alive > hang_after:
            gap = int(now - alive)
            life_log("hang", seconds=gap, stacks=_all_stacks())
            beat("hung", fault=RuntimeError("no watch pass for %ds: frozen, restarting Sentinel" % gap), force=True)
            die(3)
            return "hung"
    return "ok"


def start_hang_guard():
    _BEAT["alive_at"] = time.time()
    t = _threading.Thread(target=hang_guard, name="hang_guard", daemon=True)
    t.start()
    return t


# ---------------------------------------------------------------
# [1.9.5 I23] The watchdog: `lkey_sentinel.py --watchdog`, run by a Windows scheduled task every 10 min
# (this user only). It starts Sentinel when it is dead, and ONLY then: a hand-quit ("stopped") is
# respected, a fresh beat means alive. One decision, written to the life log.
# ---------------------------------------------------------------
WATCHDOG_STALE = 180


def watchdog_decision(b, now):
    """b = the heartbeat dict (or None). -> (start?, why)."""
    if not isinstance(b, dict) or "ts" not in b:
        return True, "no heartbeat yet"
    st = b.get("state")
    if st == "stopped":
        return False, "quit by hand: left alone"
    try:
        age = now - float(b["ts"])
    except (TypeError, ValueError):
        return True, "heartbeat unreadable"
    if st == "hung":
        return True, "it froze and closed itself"
    if age > WATCHDOG_STALE:
        return True, "heartbeat %ds old (state %s)" % (int(age), st)
    return False, "alive (beat %ds ago)" % int(age)


def run_watchdog(popen=None, now=None):
    import subprocess
    try:
        b = json.loads(beat_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        b = None
    go, why = watchdog_decision(b, time.time() if now is None else now)
    if go:
        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe") if exe.name.lower() == "python.exe" else exe
        cmd = [str(pyw if pyw.exists() else exe), str(Path(__file__).resolve()), "--tray"]
        try:
            (popen or subprocess.Popen)(cmd, cwd=str(ROOT), close_fds=True,
                                        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
            life_log("watchdog_start", why=why)
        except Exception as e:  # noqa: BLE001
            life_log("watchdog_failed", why=why, error=e)
    else:
        life_log("watchdog_ok", why=why) if "quit by hand" in why else None
    return go, why


_BREACH_STREAK = {}


# ---------------------------------------------------------------
# [BEACON] Shared status truth for the tray orb + panel.
# The beacon NEVER senses anything itself: it is the existing
# Honest Alert machinery made visible.
#   GREEN  calm
#   YELLOW breach building — the hysteresis counting 1..2 before
#          an alert may speak, made visible
#   RED    sustained danger (an alert is live)
#   BLUE   an event of interest was just written to disk
#          (crash record / blackbox) — flashes, then returns to truth
# ---------------------------------------------------------------
_BEACON = {"state": "green", "event_until": 0.0, "flash_secs": 6.0,
           "sample": {}, "last": ""}


def beacon_set(state):
    """Set the underlying truth colour (green/yellow/red)."""
    if state in ("green", "yellow", "red"):
        _BEACON["state"] = state


def beacon_event():
    """A moment of interest just landed on disk (crash record or
    blackbox). The orb flashes BLUE briefly, then returns to truth."""
    try:
        secs = float(_BEACON.get("flash_secs", 6.0))
    except (TypeError, ValueError):
        secs = 6.0
    _BEACON["event_until"] = time.time() + max(1.0, secs)


def beacon_state():
    """What the orb should show RIGHT NOW (blue overrides briefly)."""
    if time.time() < _BEACON["event_until"]:
        return "blue"
    return _BEACON["state"]


def evaluate(s, cfg, base=None):
    """Return list of (level, message) warnings for this sample.

    [A2 HONEST DANGER] DANGER (red) only for what precedes failure: Windows commit charge near its
    limit, GPU or CPU temperature at its limit. RAM % and VRAM % are BUSY (amber): a full GPU or RAM
    is normal for a game or a local AI model. With a Baseline, BUSY only fires above this PC's own
    95th percentile + busy_margin, so an always-busy PC stays calm.

    HONEST ALERT: a condition must hold for cfg['sustain_samples']
    consecutive readings before it may speak. Single-sample blips are
    recorded in the flight log, never shouted. Alerts carry evidence
    (GB + held-duration), so a warning is always checkable."""
    alerts = []
    need = int(cfg.get("sustain_samples", 3))
    poll = int(cfg.get("poll_seconds", 5))

    def chk(key, limit, label, unit="°C", extra="", level="DANGER"):
        v = s.get(key)
        breach = isinstance(v, (int, float)) and v >= limit
        streak = (_BREACH_STREAK.get(key, 0) + 1) if breach else 0
        _BREACH_STREAK[key] = streak
        if breach and streak >= need:
            alerts.append((level,
                           f"{label} {v}{unit} ≥ {limit}{unit}{extra} — held {streak * poll}s"))

    def busy_limit(key, warn):
        if base is None:
            return warn
        p = base.p95(key, int(cfg.get("baseline_min_samples", 2000)))
        return warn if p is None else max(warn, min(99.5, p + float(cfg.get("busy_margin", 3))))

    vram_extra = ""
    if "vram_used_gb" in s and "vram_total_gb" in s:
        vram_extra = f" ({s['vram_used_gb']}/{s['vram_total_gb']} GB)"
    ram_extra = f" ({s.get('ram_used_gb', '?')} GB used)" if "ram_used_gb" in s else ""

    commit_extra = (f" ({s.get('commit_gb', '?')}/{s.get('commit_limit_gb', '?')} GB)"
                    if "commit_gb" in s else "")
    chk("gpu_temp", cfg["gpu_temp_warn"], "GPU temp")
    chk("cpu_temp", cfg["cpu_temp_warn"], "CPU temp")
    chk("commit", float(cfg.get("commit_danger_pct", 95)), "Commit", "%", commit_extra)
    # [A3 HEAT] Windows itself slowing the CPU for heat = red; busy-but-slow = amber (heat OR power limit)
    pl = s.get("passive_limit")
    if isinstance(pl, (int, float)):
        thr = {"heat_throttle": round(100 - pl, 1)}
        v_ok = thr["heat_throttle"] >= float(cfg.get("heat_throttle_min", 1))
        st = (_BREACH_STREAK.get("heat_throttle", 0) + 1) if v_ok else 0
        _BREACH_STREAK["heat_throttle"] = st
        if v_ok and st >= need:
            alerts.append(("DANGER", f"CPU heat-throttle: Windows is limiting the CPU to {pl}% to cool it "
                                     f"— held {st * poll}s"))
    busy, perf = s.get("cpu"), s.get("cpu_perf")
    if isinstance(busy, (int, float)) and isinstance(perf, (int, float)):
        slow = busy >= float(cfg.get("slow_busy_pct", 85)) and perf < float(cfg.get("slow_perf_pct", 85))
        st = (_BREACH_STREAK.get("slow_load", 0) + 1) if slow else 0
        _BREACH_STREAK["slow_load"] = st
        if slow and st >= int(cfg.get("slow_load_samples", 12)):
            alerts.append(("BUSY", f"CPU slowing under load: {busy}% busy at {perf}% of rated speed "
                                   f"(heat or a power limit) — held {st * poll}s"))
    chk("ram", busy_limit("ram", cfg["ram_percent_warn"]), "RAM", "%", ram_extra, level="BUSY")
    chk("vram", busy_limit("vram", cfg["vram_percent_warn"]), "VRAM", "%", vram_extra, level="BUSY")
    return alerts


def write_blackbox(ring, alerts):
    """On alert, dump the recent sample ring so the pre-crash state survives."""
    beacon_event()   # [BEACON] blue flash: a blackbox just hit the disk
    try:
        BLACKBOX.parent.mkdir(parents=True, exist_ok=True)
        with open(BLACKBOX, "a", encoding="utf-8") as f:
            f.write(f"\n===== ALERT {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} =====\n")
            for lvl, msg in alerts:
                f.write(f"  ⚠️ {lvl}: {msg}\n")
            f.write("  --- last samples before this alert ---\n")
            for r in ring:
                f.write(f"  {json.dumps(r)}\n")
    except OSError:
        pass


def fmt(s):
    bits = [f"CPU {s.get('cpu','--')}%"]
    if s.get("cpu_temp") is not None:
        bits.append(f"{s['cpu_temp']}°C")
    bits.append(f"RAM {s.get('ram','--')}%")
    if "gpu_temp" in s:
        bits.append(f"GPU {s.get('gpu_load','--')}% {s['gpu_temp']}°C")
    if "vram" in s:
        vb = f"VRAM {s['vram']}%"
        if "vram_used_gb" in s and "vram_total_gb" in s:
            vb += f" ({s['vram_used_gb']}/{s['vram_total_gb']}G)"
        bits.append(vb)
    return " | ".join(bits)


def _running_procs():
    """Set of (pid, name) for currently running processes. Gracefully empty
    if psutil is missing."""
    out = {}
    try:
        import psutil
        for p in psutil.process_iter(attrs=["pid", "name"]):
            try:
                out[p.info["pid"]] = (p.info["name"] or "?")
            except Exception:
                continue
    except Exception:
        pass
    return out


def _recent_crash_events(within_seconds=15):
    """Read the Windows Application event log for 'Application Error' (1000)
    and .NET/app-hang crashes in the last N seconds. Returns list of dicts:
    {app, faulting_module, detail}. Windows-only; returns [] elsewhere or if
    the read fails (so the process-diff path still works on its own)."""
    events = []
    try:
        import win32evtlog  # pywin32
        import time as _t
        server = None
        htype = win32evtlog.EVENTLOG_BACKWARDS_READ | win32evtlog.EVENTLOG_SEQUENTIAL_READ
        h = win32evtlog.OpenEventLog(server, "Application")
        now = _t.time()
        recs = win32evtlog.ReadEventLog(h, htype, 0)
        for ev in recs or []:
            try:
                # EventID 1000 = Application Error; 1002 = App Hang
                eid = ev.EventID & 0xFFFF
                if eid not in (1000, 1002):
                    continue
                gen = ev.TimeGenerated
                # TimeGenerated is a pywintypes time; convert to epoch
                secs_ago = now - int(gen.timestamp()) if hasattr(gen, "timestamp") else 0
                if secs_ago > within_seconds:
                    break  # log is newest-first; older than window = stop
                ins = list(ev.StringInserts or [])
                app = ins[0] if ins else "?"
                faulting = ins[3] if len(ins) > 3 else "?"
                events.append({"app": app, "faulting_module": faulting,
                               "detail": " | ".join(ins[:8])})
            except Exception:
                continue
        win32evtlog.CloseEventLog(h)
    except Exception:
        pass  # not Windows, or pywin32 absent -> event confirmation simply off
    return events


def _log_crash(name, faulting, detail, vitals_ring, confirmed):
    """Write BOTH logs: a human line + a long-form debug block with the
    machine's vitals at the moment of death (the 'why' + the 'state')."""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    tag = "CRASH" if confirmed else "vanished"
    try:
        CRASHLOG.parent.mkdir(parents=True, exist_ok=True)
        with open(CRASHLOG, "a", encoding="utf-8") as f:
            if confirmed:
                f.write(f"[{stamp}] 💥 {name} CRASHED — faulting module: {faulting}\n")
            else:
                f.write(f"[{stamp}] ⚪ {name} closed (no crash record — likely normal exit)\n")
    except OSError:
        pass
    # long-form debug only for confirmed crashes (keeps the debug log signal-rich)
    if confirmed:
        try:
            with open(CRASHDEBUG, "a", encoding="utf-8") as f:
                f.write(f"\n===== CRASH {stamp} =====\n")
                f.write(f"  Application : {name}\n")
                f.write(f"  Faulting module: {faulting}\n")
                f.write(f"  Event detail: {detail}\n")
                f.write("  --- machine vitals in the seconds before the crash ---\n")
                for r in vitals_ring:
                    f.write(f"    {json.dumps(r)}\n")
                f.write("  (share this block with Lkey/Claude to diagnose the cause)\n")
        except OSError:
            pass


def detect_crashes(prev_procs, now_procs, vitals_ring, say, notify_telegram=True, machine=None):
    """Compare process snapshots; for anything that vanished, confirm via the
    Windows event log, log both files, and ping Telegram on a real crash.
    Returns the current process set to become 'prev' for the next poll."""
    prev_names = set(prev_procs.values())
    now_names = set(now_procs.values())
    vanished = prev_names - now_names
    # ignore our own churn + transient helpers we never care about
    ignore = {"?", "conhost.exe", "backgroundTaskHost.exe", "python.exe", "pythonw.exe"}
    vanished = {v for v in vanished if v and v not in ignore}
    if not vanished:
        return
    # ⏱️ TIMING FIX: a crashed process vanishes INSTANTLY, but Windows/WerFault
    # takes a few seconds to WRITE the crash event to the log. Checking once,
    # immediately, misses it (logs 'normal exit' for a real crash). So we retry
    # the event-log read a few times with short waits, giving WerFault time.
    crash_events = _recent_crash_events()
    _still_unmatched = {v for v in vanished
                        if not any(v.lower() in e["app"].lower()
                                   or e["app"].lower() == v.lower()
                                   for e in crash_events)}
    _retries = 0
    while _still_unmatched and _retries < 4:
        time.sleep(2)  # let WerFault finish writing the crash event
        _retries += 1
        fresh = _recent_crash_events(within_seconds=30)
        # merge any newly-appeared events
        for e in fresh:
            if e not in crash_events:
                crash_events.append(e)
        _still_unmatched = {v for v in _still_unmatched
                            if not any(v.lower() in e["app"].lower()
                                       or e["app"].lower() == v.lower()
                                       for e in crash_events)}
    for name in vanished:
        match = next((e for e in crash_events
                      if e["app"].lower() == name.lower()
                      or name.lower() in e["app"].lower()), None)
        if match:
            say(f"💥 {name} CRASHED — faulting module: {match['faulting_module']}")
            _log_crash(name, match["faulting_module"], match["detail"], vitals_ring, True)
            beacon_event()   # [BEACON] blue flash: crash record written
            if notify_telegram:
                _mach = machine or machine_label()
                _crash_sig = f"{name} {match['faulting_module']}"
                _hint = fix_hint(_crash_sig)
                send_telegram(f"💥 LKEY SENTINEL — CRASH DETECTED\n"
                              f"Machine: {_mach}\n"
                              f"Program: {name}\n"
                              f"Faulting module: {match['faulting_module']}\n"
                              f"Vitals + full debug saved to the crash log.{_hint}")
        else:
            # vanished but no crash record — log quietly, no ping (probably normal)
            _log_crash(name, "?", "", vitals_ring, False)


def watch(cfg, notify=None, stop=lambda: False, announce=True):
    import socket
    ring = []
    beat("watching", force=True)      # [v470t BEAT] the first beat: alive before the first pass
    machine_name = machine_label()  # friendly name from .env, else hostname
    say = notify or (lambda m: print(m))
    say(f"🛡️ Sentinel online ({machine_name}) — gentle watch every {cfg['poll_seconds']}s. "
        "Warns before trouble; pings Telegram on danger; logs a black box.")
    # [v470t BEAT] the startup ping goes once per start, never once per restart: a fault that
    # repeats must not ping the phone every 2 min (the beat carries it, and Lkey says it).
    if announce and send_telegram(f"🛡️ Sentinel is now watching {machine_name}. "
                                  "You'll get a message here if anything gets dangerous."):
        say("   📡 Telegram link confirmed — startup ping sent to you.")
    gate = AlertGate(int(cfg.get("alert_reminder_seconds", 3600)))   # [A2] one alert per episode
    base = Baseline(BASELINE_FILE)                                   # [A2] this PC's own normal
    prev_procs = _running_procs()   # baseline for crash detection
    while not stop():
        s = sample()
        ring.append(s)
        ring[:] = ring[-cfg["history_ring"]:]
        # 💥 crash detection: did anything die since last poll?
        now_procs = _running_procs()
        try:
            detect_crashes(prev_procs, now_procs, ring, say, machine=machine_name)
        except Exception:
            pass
        prev_procs = now_procs
        alerts = evaluate(s, cfg, base)
        base.add(s)
        base.maybe_save()
        danger = [a for a in alerts if a[0] == "DANGER"]
        # [BEACON] turn the streak machinery into colour truth
        _BEACON["sample"] = s
        _BEACON["flash_secs"] = float(cfg.get("event_flash_seconds", 6))
        _need_b = int(cfg.get("sustain_samples", 3))
        if danger:
            beacon_set("red")
        elif alerts or any(0 < v < _need_b for v in _BREACH_STREAK.values()):
            beacon_set("yellow")
        else:
            beacon_set("green")
        speak, note = gate.decide(alerts, time.time())
        if note:
            _busy_note(note, fmt(s))       # [A2] busy = one quiet log line per episode, no ping
        if speak:
            for lvl, msg in speak:
                say(f"⚠️ {msg} — save your work / expect instability")
            write_blackbox(ring, speak)
            summary = "; ".join(m for _, m in speak)
            try:
                hogs = memory_hogs(top=5)
            except Exception:
                hogs = []
            hog_line = ("\nTop memory: " + ", ".join(hogs)) if hogs else ""
            if send_telegram(f"🛡️ LKEY SENTINEL — {machine_name}\n"
                             f"⚠️ {summary}\nState: {fmt(s)}{hog_line}"):
                say("   📡 Telegram alert sent (with memory report).")
        _BEAT["passes"] += 1             # [v470t BEAT] a pass that reached its end ...
        _BEAT["last_pass_at"] = time.time()   # [1.9.5 HANG GUARD] ... and when
        beat("watching")                 # ... and the beat: one small file every HEARTBEAT_EVERY s
        time.sleep(max(2, int(cfg["poll_seconds"])))


def supervise(cfg, report, stopped, run=None, nap=None):
    """[WATCH_SUPERVISOR] + [v470t BEAT] The guarded loop, at module level so its poles reach it;
    the tray's watch thread and the console both run it. watch() reads nvidia-smi, psutil and WMI,
    and any of them can throw after a driver reset or a Windows update: ONE throw used to unwind the
    whole loop and end the watch while the orb stayed green (Jul 28 2026, 23:29:09: two days of no
    readings). Running-but-mute is worse than crashed. So: catch everything, say so where Sentinel
    reports, write it into the beat (Lkey reads it), and start the watch again, backing off 15 s,
    30 s ... 2 min, never giving up. A clean return counts as a fault too: watch() only ends through
    stop. The startup ping goes on the first start only. -> "stopped" once asked to stop."""
    run = run or watch
    nap = nap or time.sleep
    back, first = 15, True
    while not stopped():
        try:
            run(cfg, notify=report, stop=stopped, announce=first)
            if stopped():
                return "stopped"                      # asked to stop: a clean end
            fault = RuntimeError("the watch ended on its own")
        except Exception as e:  # noqa: BLE001 -- catching everything is this guard's whole job
            fault = e
        first = False
        beat("restarting", fault=fault, force=True)
        try:
            report(f"\u26a0\ufe0f Sentinel: the watch stopped ({type(fault).__name__}: "
                   f"{_hide_keys(fault)[:120]}) \u2014 restarting in {back}s.")
        except Exception:  # noqa: BLE001
            pass
        for _ in range(back):                         # stays responsive to stop
            if stopped():
                return "stopped"
            _BEAT["alive_at"] = time.time()           # [1.9.5] backing off is alive, not hung
            nap(1)
        back = min(back * 2, 120)                     # back off, but never give up
    return "stopped"


NEVER_TOUCH = [
    # games / launchers / platforms
    "steam", "epicgames", "riotclient", "leagueclient", "valorant",
    "xbox", "gamebar", "battlenet", "origin", "eaapp", "ubisoft",
    "gog", "rockstar", "minecraft",
    # voice / social while gaming
    "discord", "teamspeak", "mumble", "obs", "streamlabs",
    # anti-cheat — killing these = instant ban or crash
    "easyanticheat", "eac", "battleye", "vanguard", "vgtray", "vgc",
    # the OS itself
    "explorer", "dwm", "csrss", "winlogon", "services", "svchost",
    "system", "registry", "lsass", "wininit", "smss", "ntoskrnl",
    # our own watcher
    "sentinel", "python", "pythonw",
]

# The ONLY family we will offer to close: extra browser helper processes.
# (The main browser window stays; only surplus background renderers go —
#  and never if the browser is the focused window.)
SAFE_TO_SUGGEST = ["chrome", "msedge", "firefox", "brave", "opera"]


def _foreground_pid():
    """PID of the window she's actually using RIGHT NOW. Always spared."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value
    except Exception:
        return None


def _foreground_family_pids():
    """The focused window's PID plus its parent and children — i.e. the whole
    game+launcher+anticheat lineage she's actively using. ALL sacred.
    Works for ANY game, even one this code has never seen, because it never
    needs the game's name — only that it's what she's using right now."""
    sacred = set()
    fg = _foreground_pid()
    if fg is None:
        return sacred
    sacred.add(fg)
    try:
        import psutil
        try:
            proc = psutil.Process(fg)
            # walk UP to parents (launcher) and DOWN to children (helpers)
            par = proc.parent()
            hops = 0
            while par and hops < 4:
                sacred.add(par.pid)
                par = par.parent()
                hops += 1
            for child in proc.children(recursive=True):
                sacred.add(child.pid)
            # also spare siblings sharing the immediate parent (game + its
            # sibling helper processes launched by the same launcher)
            if proc.parent():
                for sib in proc.parent().children(recursive=True):
                    sacred.add(sib.pid)
        except Exception:
            pass
    except Exception:
        pass
    return sacred


def memory_hogs(top=6):
    """REPORT ONLY: the biggest RAM users right now, for the Telegram alert.
    Pure observation — closes nothing."""
    out = []
    try:
        import psutil
        procs = []
        for p in psutil.process_iter(attrs=["pid", "name", "memory_info"]):
            try:
                mb = p.info["memory_info"].rss / 1_048_576
                procs.append((mb, p.info["name"] or "?", p.info["pid"]))
            except Exception:
                continue
        for mb, name, pid in sorted(procs, reverse=True)[:top]:
            out.append(f"{name} {mb:.0f}MB")
    except Exception:
        pass
    return out


def free_browser_tabs(dry_run=True, notify=print):
    """MANUAL, OPT-IN. The ONLY things it will ever close: surplus background
    processes of plain WEB BROWSERS. It spares, unconditionally:
      - anything on NEVER_TOUCH
      - the entire foreground family (her game + launcher + anti-cheat +
        helpers), identified by what she's USING, not by name
      - each browser's main window (largest process of that browser)
    Anything that is not a known web browser is never even a candidate, so
    a brand-new game/engine/launcher she's never run is safe automatically."""
    import psutil
    sacred = _foreground_family_pids()

    by_name = {}
    for p in psutil.process_iter(attrs=["pid", "name", "memory_info"]):
        try:
            nm = (p.info["name"] or "").lower()
        except Exception:
            continue
        # allowlist: MUST be a known browser, and not on the never list
        if any(b in nm for b in SAFE_TO_SUGGEST) and not any(x in nm for x in NEVER_TOUCH):
            by_name.setdefault(nm, []).append(p)

    victims = []
    for nm, plist in by_name.items():
        if len(plist) <= 1:
            continue  # lone process = main window; never touch
        plist.sort(key=lambda p: p.info["memory_info"].rss, reverse=True)
        for p in plist[1:]:                       # helpers only, main spared
            if p.info["pid"] in sacred:
                continue                          # focused browser + family spared
            victims.append(p)

    if not victims:
        notify("🧹 Nothing safe to free — only essential/foreground apps running. "
               "(Her game and everything she's using are always protected.)")
        return 0

    if dry_run:
        preview = ", ".join(f"{p.info['name']}({p.info['pid']})" for p in victims[:8])
        notify(f"🧹 Would free {len(victims)} background browser tab(s): {preview}")
        return len(victims)

    freed = 0
    for p in victims:
        try:
            p.terminate()
            freed += 1
        except Exception:
            pass
    try:
        psutil.wait_procs(victims, timeout=3)
    except Exception:
        pass
    notify(f"🧹 Freed {freed} background browser tab(s). Everything she was "
           "using — game, launcher, voice, anti-cheat — left untouched.")
    return freed


# ---------------------------------------------------------------
# [BEACON] The orb, its frames, the Panel, and the tray runner.
# Research-verified (Grok + Gemini, independently): the Windows tray
# can only ever display a static icon, so all animation is swapping
# pre-rendered frames. We render every frame ONCE at startup —
# negligible CPU, no per-tick drawing, no GDI leak risk (pystray
# manages the handles).
# ---------------------------------------------------------------
_BEACON_RGB = {
    "green":  (72, 199, 116),
    "yellow": (232, 176, 46),
    "red":    (226, 61, 55),
    "blue":   (66, 158, 235),
}
_BEACON_WORD = {
    "green": "calm",
    "yellow": "watching a rise",
    "red": "DANGER sustained",
    "blue": "event logged",
}


def _beacon_frames(animate=True, size=64, steps=20):
    """Pre-render every orb frame at startup. animate=False builds a
    single calm frame per colour — the photosensitivity law: with the
    breath off there is NO periodic redraw at all, only a swap when
    the state itself changes."""
    from PIL import Image, ImageDraw
    import math
    frames = {}
    for name, (r, g, b) in _BEACON_RGB.items():
        seq = []
        n = steps if animate else 1
        for i in range(n):
            phase = math.sin(2 * math.pi * i / n) if animate else 0.0
            rad = 20 + 3 * phase                       # gentle breath, +/-3px
            glow = int(60 + 35 * (phase + 1) / 2)      # halo follows softly
            img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            c = size / 2
            d.ellipse([c - rad - 5, c - rad - 5, c + rad + 5, c + rad + 5],
                      fill=(r, g, b, glow))
            d.ellipse([c - rad, c - rad, c + rad, c + rad],
                      fill=(r, g, b, 255))
            seq.append(img)
        frames[name] = seq
    return frames


def _open_panel(state, cfg, actions):
    """[PANEL v1.2] Optional always-on-top mini window. PURE STDLIB tkinter
    so the public tool stays dependency-light for gamers. Sanctuary-dark
    (or Glass Engine) live bars + flight-recorder sparkline + the tools
    as buttons. ONE thread owns the Panel for its whole life; clicking
    the header orb to cycle dark<->glass REBUILDS the window inside that
    same thread — never a second Tk, never a race. If a previous panel
    thread died badly, the alive-check below self-heals the state."""
    th = state.get("panel_thread")
    if th is not None and th.is_alive() and state.get("panel_alive"):
        state["panel_lift"] = True       # already open -> tick() lifts it
        return
    state["panel_alive"] = False         # heal any wedged flag
    import threading

    def _run():
        try:
            import tkinter as tk
        except Exception:
            _BEACON["last"] = "Panel needs tkinter (python.org builds include it)"
            return
        state["panel_alive"] = True
        try:
            while True:                  # one lap per skin; same thread rebuilds
                mode = str(cfg.get("panel_mode", "dark")).lower()
                if mode == "glass":   # [GLASS ENGINE] the Sanctuary sensory mode
                    BG, FG, DIM, ACC = "#050505", "#00EE66", "#008833", "#00FF88"
                    BAR_BG, BTN_BG, BTN_ABG = "#0A0A0A", "#031503", "#052505"
                    _alpha = 0.85
                else:                 # Sanctuary dark (default)
                    BG, FG, DIM, ACC = "#121417", "#d7dde2", "#8b949e", "#8FBC8F"
                    BAR_BG, BTN_BG, BTN_ABG = "#232a31", "#1b2026", "#232a31"
                    _alpha = 1.0
                COLS = {"green": "#48c774", "yellow": "#e8b02e",
                        "red": "#e23d37", "blue": "#429eeb"}
                root = tk.Tk()
                root.title("Sentinel")
                root.configure(bg=BG)
                root.attributes("-topmost", True)
                root.resizable(False, False)
                try:
                    root.attributes("-alpha", _alpha)   # [GLASS ENGINE] translucency
                except Exception:
                    pass

                head = tk.Canvas(root, width=304, height=32, bg=BG, highlightthickness=0)
                head.pack(padx=12, pady=(10, 0))
                bars = tk.Canvas(root, width=304, height=118, bg=BG, highlightthickness=0)
                bars.pack(padx=12)
                spark = tk.Canvas(root, width=304, height=64, bg=BG, highlightthickness=0)
                spark.pack(padx=12, pady=(6, 2))
                last = tk.Label(root, bg=BG, fg=DIM, font=("Segoe UI", 8),
                                wraplength=294, justify="left", anchor="w")
                last.pack(padx=12, fill="x")
                btnrow = tk.Frame(root, bg=BG)
                btnrow.pack(padx=12, pady=(4, 10), fill="x")
                for i in range(2):
                    btnrow.columnconfigure(i, weight=1)
                for idx, (label, fn) in enumerate(actions.items()):
                    tk.Button(btnrow, text=label, command=fn, bg=BTN_BG, fg=FG,
                              activebackground=BTN_ABG, activeforeground=FG,
                              relief="flat", font=("Segoe UI", 8), padx=6, pady=3
                              ).grid(row=idx // 2, column=idx % 2,
                                     padx=3, pady=2, sticky="ew")

                def bar(y, label, val, text):
                    bars.create_text(4, y, anchor="w", fill=FG,
                                     font=("Segoe UI", 8), text=label)
                    x0, x1 = 56, 300
                    bars.create_rectangle(x0, y - 5, x1, y + 5,
                                          outline=BAR_BG, width=1)
                    if isinstance(val, (int, float)):
                        frac = max(0.0, min(1.0, float(val) / 100.0))
                        bars.create_rectangle(x0, y - 5, x0 + frac * (x1 - x0), y + 5,
                                              fill=ACC, width=0)
                    bars.create_text(x1, y - 12, anchor="e", fill=DIM,
                                     font=("Segoe UI", 7), text=text)

                def _spark_points():
                    try:
                        lines = FLIGHT_LOG.read_text(encoding="utf-8").strip().splitlines()
                        if len(lines) < 3:
                            return [], ""
                        hdr = lines[0].split(",")
                        col = "gpu_temp" if "gpu_temp" in hdr else "cpu"
                        ci = hdr.index(col)
                        pts = []
                        for ln in lines[-120:]:
                            parts = ln.split(",")
                            if parts and parts[0] != "date" and len(parts) > ci:
                                try:
                                    pts.append(float(parts[ci]))
                                except ValueError:
                                    pass
                        return pts, col
                    except Exception:
                        return [], ""

                def tick():
                    try:
                        if not state.get("panel_alive"):
                            return
                        _call = state.pop("panel_call", None)   # [1.12] run queued windows on THIS Tk thread
                        if _call:
                            try:
                                _call()
                            except Exception as _ce:
                                _BEACON["last"] = f"Could not open that window: {_ce}"
                        if state.pop("panel_lift", False):
                            root.deiconify()
                            root.lift()
                            root.attributes("-topmost", True)
                        s = dict(_BEACON.get("sample") or {})
                        st = beacon_state()
                        head.delete("all")
                        head.create_oval(4, 7, 22, 25, fill=COLS.get(st, ACC), width=0)
                        head.create_text(30, 16, anchor="w", fill=FG,
                                         font=("Segoe UI", 10, "bold"),
                                         text=f"{_BEACON_WORD[st]} · {machine_label()}")
                        bars.delete("all")
                        cpu_txt = f"{s.get('cpu', '--')}%"
                        if s.get("cpu_temp") is not None:
                            cpu_txt += f" · {s['cpu_temp']}°C"
                        bar(16, "CPU", s.get("cpu"), cpu_txt)
                        ram_txt = f"{s.get('ram', '--')}%"
                        if "ram_used_gb" in s:
                            ram_txt += f" · {s['ram_used_gb']} GB"
                        bar(44, "RAM", s.get("ram"), ram_txt)
                        if "gpu_load" in s or "gpu_temp" in s:
                            gpu_txt = f"{s.get('gpu_load', '--')}%"
                            if "gpu_temp" in s:
                                gpu_txt += f" · {s['gpu_temp']}°C"
                        else:
                            gpu_txt = "no NVML"
                        bar(72, "GPU", s.get("gpu_load"), gpu_txt)
                        if "vram" in s:
                            vr_txt = f"{s.get('vram', '--')}%"
                            if "vram_total_gb" in s:
                                vr_txt += (f" · {s.get('vram_used_gb', '?')}"
                                           f"/{s.get('vram_total_gb', '?')} GB")
                        else:
                            vr_txt = "no NVML"
                        bar(100, "VRAM", s.get("vram"), vr_txt)
                        spark.delete("all")
                        pts, col = _spark_points()
                        spark.create_text(4, 8, anchor="w", fill=DIM, font=("Segoe UI", 7),
                                          text=f"flight recorder · {col or 'no data yet'}")
                        if len(pts) >= 2:
                            lo, hi = min(pts), max(pts)
                            span = (hi - lo) or 1.0
                            w, h = 304, 64
                            step = (w - 8) / (len(pts) - 1)
                            coords = []
                            for i2, v in enumerate(pts):
                                coords += [4 + i2 * step,
                                           h - 6 - (v - lo) / span * (h - 22)]
                            spark.create_line(*coords, fill=ACC, width=1)
                            spark.create_text(300, 8, anchor="e", fill=DIM,
                                              font=("Segoe UI", 7), text=f"{lo:.0f}-{hi:.0f}")
                        if _BEACON.get("last"):
                            last.config(text=_BEACON["last"][:160])
                        root.after(2000, tick)
                    except Exception:
                        return            # window died mid-draw: stop quietly

                def _cycle_mode(_e=None):
                    # [GLASS ENGINE v1.2] persist the new skin, then let THIS
                    # thread's loop rebuild — never a second window, no race
                    new_mode = "glass" if mode != "glass" else "dark"
                    cfg["panel_mode"] = new_mode
                    try:
                        _cur = {}
                        try:
                            _cur = json.loads(CFG.read_text(encoding="utf-8"))
                        except Exception:
                            pass
                        _cur["panel_mode"] = new_mode
                        CFG.write_text(json.dumps(_cur, indent=2), encoding="utf-8")
                    except OSError:
                        pass
                    state["panel_restyle"] = True
                    try:
                        root.destroy()
                    except Exception:
                        pass
                head.bind("<Button-1>", _cycle_mode)

                def on_close():
                    try:
                        root.destroy()
                    except Exception:
                        pass
                root.protocol("WM_DELETE_WINDOW", on_close)
                tick()
                root.mainloop()
                if state.pop("panel_restyle", False):
                    continue             # same thread, new skin
                break
        finally:
            state["panel_alive"] = False

    t = threading.Thread(target=_run, daemon=True)
    state["panel_thread"] = t
    t.start()


def _self_icon(here):
    """[SELF-HEAL] The Sentinel's own face. Prefers a shipped
    LKEY_SENTINEL.ico; otherwise draws one from the same orb it wears in
    the tray, written in classic BMP frames — the only ICO encoding every
    Windows shell path accepts (PNG-framed icons silently fall back to
    generic on .bat/.vbs shortcuts). No download, no new dependency."""
    ico = here / "LKEY_SENTINEL.ico"
    try:
        if ico.exists() and ico.stat().st_size > 2000:
            return ico
    except Exception:
        pass
    try:
        import struct
        from PIL import Image, ImageDraw
        sizes = [16, 24, 32, 48, 64, 128, 256]
        frames = []
        for sz in sizes:
            img = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            c = sz / 2.0
            r = sz * 0.33
            glow = sz * 0.10
            d.ellipse([c - r - glow, c - r - glow, c + r + glow, c + r + glow],
                      fill=(72, 199, 116, 80))
            d.ellipse([c - r, c - r, c + r, c + r], fill=(72, 199, 116, 255))
            d.ellipse([c - r * 0.55, c - r * 0.62, c + r * 0.30, c + r * 0.15],
                      fill=(168, 245, 195, 170))
            px = img.load()
            w = h = sz
            hdr = struct.pack('<IiiHHIIiiII', 40, w, h * 2, 1, 32, 0, 0, 0, 0, 0, 0)
            xor = bytearray()
            for y in range(h - 1, -1, -1):
                for x in range(w):
                    _r, _g, _b, _a = px[x, y]
                    xor += bytes((_b, _g, _r, _a))
            row_bytes = ((w + 31) // 32) * 4
            frames.append((sz, hdr + bytes(xor) + bytes(bytearray(row_bytes * h))))
        head = struct.pack('<HHH', 0, 1, len(frames))
        offset = 6 + 16 * len(frames)
        entries, blobs = b'', b''
        for sz, data in frames:
            b = sz if sz < 256 else 0
            entries += struct.pack('<BBBBHHII', b, b, 0, 0, 1, 32, len(data), offset)
            blobs += data
            offset += len(data)
        ico.write_bytes(head + entries + blobs)
        return ico
    except Exception:
        return None


def _heal_shortcut():
    """[SELF-HEAL] Make the desktop shortcut exist and wear the orb.
    The updater ships CODE, never Windows shortcut objects — so the app
    repairs its own on every start. Idempotent, silent, non-Windows safe."""
    import os as _os
    if _os.name != "nt":
        return
    try:
        import subprocess as _sp
        here = Path(__file__).resolve().parent
        ico = _self_icon(here)
        if ico is None:
            return
        # [PIN v2] Windows will not hold a taskbar pin on a shortcut whose
        # target is a .bat, so pointing at START_SENTINEL.bat meant the pin
        # vanished the moment the app closed. sys.executable is the
        # interpreter actually running us — a real .exe, correct on every
        # machine, no hardcoded path. Prefer pythonw so nothing flashes.
        _py = sys.executable
        if _py.lower().endswith("python.exe"):
            _pw = _py[:-len("python.exe")] + "pythonw.exe"
            if Path(_pw).exists():
                _py = _pw
        target = _py
        _args = '"' + str(Path(__file__).resolve()) + '" --tray'
        ps = (
            "$sh=New-Object -ComObject WScript.Shell;"
            "$p=[Environment]::GetFolderPath('Desktop')+'\\Lkey Sentinel.lnk';"
            "$s=$sh.CreateShortcut($p);"
            "$s.TargetPath='" + target + "';"
            "$s.Arguments='" + _args + "';"   # [PIN v2]
            "$s.WorkingDirectory='" + str(here) + "';"
            "$s.IconLocation='" + str(ico) + ",0';"
            "$s.Save()"
        )
        _sp.run([_sys_exe("WindowsPowerShell", "v1.0", "powershell.exe"), "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                capture_output=True, timeout=25)
    except Exception:
        pass


# ---------------------------------------------------------------
# [PERF DOCTOR] every rival shows numbers; this one says what's wrong
# ---------------------------------------------------------------
_DOCTOR_HEAVY = {
    "msmpeng.exe": ("Windows Defender is scanning in the background",
                    "Add your game and project folders to Defender's exclusion "
                    "list (Windows Security > Virus & threat protection > "
                    "Manage settings > Exclusions)."),
    "searchindexer.exe": ("Windows Search is rebuilding its index",
                          "It settles on its own. If it never does, rebuild the "
                          "index in Indexing Options > Advanced."),
    "vmmem": ("WSL / a virtual machine is holding a large block of memory",
              "Cap it in C:\\Users\\<you>\\.wslconfig with memory=8GB and "
              "autoMemoryReclaim=gradual, then run: wsl --shutdown"),
    "vmmemwsl": ("WSL is holding a large block of memory",
                 "Cap it in .wslconfig (memory=8GB, autoMemoryReclaim=gradual), "
                 "then: wsl --shutdown"),
    "ollama.exe": ("A local AI model is resident in memory",
                   "That is normal while you use it. Free it with: ollama stop <model>"),
    "tiworker.exe": ("Windows Update is installing in the background",
                     "Let it finish, or pause updates while you play."),
    "compattelrunner.exe": ("Windows telemetry is collecting data",
                            "Safe to end. It reschedules itself; harmless either way."),
    "onedrive.exe": ("OneDrive is syncing files",
                     "Pause syncing while you work: tray icon > Pause sync."),
}


def _doctor_procs(top=8):
    """Heaviest processes right now. Read-only."""
    out = []
    try:
        import psutil
        procs = []
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                p.cpu_percent(None)
                procs.append(p)
            except Exception:
                continue
        time.sleep(0.4)                     # one short window for real CPU %
        # [DOCTOR v1.1] the idle process is the CPU NOT being used —
        # listing it as "heaviest" is nonsense and hides the real cause.
        _skip = {"system idle process", "idle", "system", ""}
        try:
            _cores = max(1, psutil.cpu_count() or 1)
        except Exception:
            _cores = 1
        rows = []
        for p in procs:
            try:
                _nm = p.info.get("name") or "?"
                if _nm.lower() in _skip:
                    continue
                rows.append((_nm,
                             p.cpu_percent(None) / _cores,   # normalised: 100% = whole machine
                             (p.info.get("memory_info").rss if p.info.get("memory_info") else 0) / 1e9))
            except Exception:
                continue
        rows.sort(key=lambda r: (r[1], r[2]), reverse=True)
        out = rows[:top]
    except Exception:
        pass
    return out


# ---------------------------------------------------------------
# [1.11 EXPLAIN MY PC] plain-words cards for things that normally take an expert.
# Read-only: every card only READS Windows; nothing is changed. Parsers are pure
# (tested by the poles); the PowerShell readers are thin and time-limited.
# ---------------------------------------------------------------
def _ps_json(cmd, timeout=25):
    """Run one read-only PowerShell command, return parsed JSON or None. Never raises."""
    try:
        import subprocess as _sp
        r = _sp.run([_sys_exe("WindowsPowerShell", "v1.0", "powershell.exe"), "-NoProfile", "-NonInteractive",
                     "-Command", cmd + " | ConvertTo-Json -Depth 3 -Compress"],
                    capture_output=True, text=True, timeout=timeout,
                    creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0))
        out = (r.stdout or "").strip()
        if not out:
            return None
        v = json.loads(out)
        return v
    except Exception:
        return None


def _as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


_UPDATE_KINDS = (
    ("security intelligence update", "Defender virus definitions (routine, several a day)"),
    ("malicious software removal tool", "Microsoft's monthly malware sweep"),
    ("cumulative update for .net", ".NET update (helps programs that use .NET)"),
    (".net framework", ".NET update (helps programs that use .NET)"),
    ("cumulative update", "the monthly Windows update (security fixes)"),
    ("security update", "a Windows security fix"),
    ("driver", "a driver update (hardware)"),
    ("feature update", "a big Windows version upgrade"),
)
_RESULT = {1: "still installing", 2: "installed OK", 3: "installed with warnings", 4: "FAILED", 5: "stopped"}


def _ms_date(v):
    """PowerShell JSON dates look like /Date(1797070000000)/ ; return 'YYYY-MM-DD HH:MM' or ''."""
    try:
        import re as _r
        m = _r.search(r"(\d{10,})", str(v))
        if not m:
            return str(v)[:16]
        return datetime.fromtimestamp(int(m.group(1)) / 1000).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def explain_updates(data):
    """data: {'history': [{Title, Date, ResultCode}], 'reboot': bool, 'start': int, 'end': int}
    -> (headline, [lines]) in plain words."""
    data = data or {}
    lines, failed = [], 0
    for h in _as_list(data.get("history"))[:12]:
        t = str(h.get("Title", "")).strip()
        low = t.lower()
        kind = next((k for key, k in _UPDATE_KINDS if key in low), None)
        if kind is None:
            import re as _r0
            if _r0.search(r"\d{4}-\d{2} update", low):
                kind = "the monthly Windows update"
            elif "microsoft." in low or _r0.match(r"9[a-z0-9]{11}-", low):
                kind = "a Microsoft Store app update (" + t.split("-", 1)[-1][:40] + ")"
            else:
                kind = t[:60] or "an update"
        res = _RESULT.get(h.get("ResultCode"), "status unknown")
        failed += res == "FAILED"
        kb = ""
        import re as _r
        m = _r.search(r"KB\d{6,8}", t)
        if m:
            kb = f" ({m.group(0)})"
        lines.append(f"{_ms_date(h.get('Date'))}  {kind}{kb}: {res}")
    if not lines:
        lines.append("No update history could be read (Windows may need a restart, or this PC blocks it).")
    reb = bool(data.get("reboot"))
    st, en = data.get("start"), data.get("end")
    hours = f"{st}:00 to {en}:00" if isinstance(st, int) and isinstance(en, int) else "not set (Windows guesses them)"
    lines.append(f"Active hours (Windows will not restart inside these): {hours}")
    if reb:
        head = "An update is waiting for a restart. It finishes the next time you restart; outside your active hours Windows may do it by itself."
    elif failed:
        head = f"{failed} update(s) failed. Usually the next try works; if one keeps failing, its KB number is the thing to look up."
    else:
        head = "Windows is up to date and nothing is waiting for a restart."
    return head, lines


def _read_updates():
    hist = _ps_json("$s=New-Object -ComObject Microsoft.Update.Session; $h=$s.CreateUpdateSearcher(); "
                    "$n=$h.GetTotalHistoryCount(); $(if($n -gt 0){$h.QueryHistory(0,[Math]::Min(12,$n)) | "
                    "Where-Object {$_.Title} | Select-Object Title,ResultCode,"
                    "@{n='Date';e={$_.Date.ToLocalTime().ToString('yyyy-MM-dd HH:mm')}}})")
    reb = _ps_json("Test-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\WindowsUpdate\\Auto Update\\RebootRequired'")
    ah = _ps_json("Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\WindowsUpdate\\UX\\Settings' -ErrorAction SilentlyContinue | "
                  "Select-Object ActiveHoursStart,ActiveHoursEnd") or {}
    return {"history": hist, "reboot": bool(reb), "start": ah.get("ActiveHoursStart"), "end": ah.get("ActiveHoursEnd")}


_KNOWN_STARTUP = {
    "sentinel": "Sentinel, this program (keep)", "lkey": "Lkey (keep)", "tailscale": "Tailscale, private network (keep if you use it)",
    "onedrive": "OneDrive file sync (keep if you use it)", "steam": "Steam game launcher (safe to turn off)",
    "discord": "Discord (safe to turn off)", "securityhealth": "Windows Security tray icon (keep)",
    "ngenuity": "HyperX lighting app (has hogged this PC before; turn off if not needed)",
    "lightingservice": "ASUS lighting (has hogged this PC before; turn off if not needed)",
    "edge": "Microsoft Edge helper (safe to turn off)", "teams": "Microsoft Teams (safe to turn off)",
    "spotify": "Spotify (safe to turn off)", "epic": "Epic Games launcher (safe to turn off)",
    "sharex": "ShareX screenshot tool (keep if you use it)", "keepass": "KeePassXC password vault (keep)",
    "docker": "Docker Desktop (heavy; safe to turn off when you are not running containers)",
    "googlechromeautolaunch": "Chrome opening itself at login (safe to turn off)",
    "rtkaud": "Realtek audio driver helper (keep: your sound needs it)",
}


def explain_startup(items):
    """items: [{Name, Command, Location}] -> (headline, [lines])."""
    lines, seen = [], {}
    for it in _as_list(items):
        name = str(it.get("Name", "?")).strip()
        key = name.lower().replace(".lnk", "").strip()
        seen[key] = seen.get(key, 0) + 1
        blob = (name + " " + str(it.get("Command", ""))).lower()
        note = next((v for k, v in _KNOWN_STARTUP.items() if k in blob), "not on Sentinel's list: look it up before turning it off")
        lines.append(f"{name}: {note}")
    dup = [k for k, c in seen.items() if c > 1]
    for k in dup:
        lines.append(f"'{k}' starts {seen[k]} times: one entry is enough (the extra one only wastes a few seconds at login).")
    n = sum(seen.values())
    head = (f"{n} program(s) start when you log in." + (" Fewer means a faster start." if n > 8 else "")) if n else \
        "No login programs could be read."
    lines.append("To turn one off: Task Manager > Startup apps > right-click > Disable (undo the same way).")
    return head, lines


def _read_startup():
    return _ps_json("Get-CimInstance Win32_StartupCommand | Select-Object Name,Command,Location")


def explain_crashes(events):
    """events: [{Id, ProviderName, Message, TimeCreated}] from the last 7 days -> (headline, [lines])."""
    import re as _r
    apps, shut = {}, 0
    for e in _as_list(events):
        i = e.get("Id")
        msg = str(e.get("Message", ""))
        if i in (1000, 1002):
            m = (_r.search(r"Faulting application name:?\s*([\w .()-]+?\.exe)", msg, _r.I)
                 or _r.search(r"The program\s+([\w .()-]+?\.exe)", msg, _r.I)
                 or _r.search(r"([\w.()-]+\.exe)", msg, _r.I))
            name = m.group(1).strip() if m else "a program Windows did not name"
            apps[name] = apps.get(name, 0) + 1
        elif i in (41, 6008):
            shut += 1
    lines = [f"{a}: crashed or froze {c} time(s)" for a, c in sorted(apps.items(), key=lambda x: -x[1])[:10]]
    if shut:
        lines.append(f"The PC lost power or was cut off without shutting down {shut} time(s) (power cut, hard reset or a freeze).")
    if not lines:
        return "No crashes or sudden shutdowns in the last 7 days.", ["Clean week."]
    top = lines[0].split(":")[0]
    if top.lower() in ("pythonw.exe", "python.exe"):
        tip = " That is Python running background tools (Sentinel or Lkey's helpers): their own crash logs name which one."
    else:
        tip = " Updating or reinstalling that program is the usual fix."
    return (f"Most trouble this week: {top}." + tip, lines)


def _read_crashes():
    return _ps_json("$t=(Get-Date).AddDays(-7); @(Get-WinEvent -FilterHashtable @{LogName='Application';Id=1000,1002;StartTime=$t} "
                    "-MaxEvents 60 -ErrorAction SilentlyContinue) + @(Get-WinEvent -FilterHashtable @{LogName='System';Id=41,6008;"
                    "StartTime=$t} -MaxEvents 20 -ErrorAction SilentlyContinue) | Select-Object Id,ProviderName,Message,TimeCreated")


def explain_my_pc():
    """All three cards as one printable text. Read-only. Never raises."""
    out = []
    for title, fn, reader in (("UPDATES", explain_updates, _read_updates),
                              ("STARTS WITH WINDOWS", explain_startup, _read_startup),
                              ("CRASHES AND FREEZES (7 days)", explain_crashes, _read_crashes)):
        try:
            head, lines = fn(reader())
        except Exception as e:
            head, lines = f"Could not read this one ({e}).", []
        out.append(f"== {title}\n{head}\n" + "\n".join("  - " + l for l in lines))
    return "\n\n".join(out)



# ---------------------------------------------------------------
# [1.12 SETTINGS + REPAIRS] one window, every choice one click, every repair explained first.
# ---------------------------------------------------------------
LOOKS = {   # name -> settings it sets (the Looks switch; "Auto" comes with the 1.14 focus mode)
    "Pretty":   {"panel_mode": "glass", "beacon_animate": True},
    "Balanced": {"panel_mode": "dark",  "beacon_animate": True},
    "Lite":     {"panel_mode": "dark",  "beacon_animate": False},
}
SENSITIVITY = {   # name -> alert thresholds
    "Calm":      {"gpu_temp_warn": 88, "cpu_temp_warn": 95, "ram_percent_warn": 95, "vram_percent_warn": 97},
    "Normal":    {"gpu_temp_warn": 83, "cpu_temp_warn": 90, "ram_percent_warn": 92, "vram_percent_warn": 94},
    "Watchful":  {"gpu_temp_warn": 78, "cpu_temp_warn": 85, "ram_percent_warn": 88, "vram_percent_warn": 90},
}


def apply_choice(cfg, table, name, key):
    """Save one Looks/Sensitivity choice and every setting it implies. Returns the dict applied."""
    vals = dict(table[name])
    for k, v in vals.items():
        save_setting(cfg, k, v)
    save_setting(cfg, key, name)
    return vals


def current_choice(cfg, table, key, default):
    n = cfg.get(key)
    return n if n in table else default


def _own_startup(name, cmd=""):
    """[1.12.2] True only for Sentinel's own start-up entries or shortcuts."""
    n, v = str(name).strip().lower(), str(cmd).lower().replace("/", "\\")
    rn = "lkey sentinel"
    if n.endswith(".lnk"):
        n = n[:-4]
        if n == "sentinel" or n == "start_sentinel":
            return True
    return (n == rn or n.startswith(rn + " ")
            or "\\lkey_sentinel.py" in v or v.startswith("lkey_sentinel.py") or '"lkey_sentinel.py' in v
            or " lkey_sentinel.py" in v or "start_sentinel.bat" in v)


def startup_duplicate(items, appdata="", programdata=""):
    """[1.12] Read Windows' own startup list (Win32_StartupCommand: Name, Command, Location). If
    Sentinel is listed 2+ times, return the ONE entry to set aside, easiest first:
    a shortcut in the user's Startup folder, then the user's Run key, then the all-users places
    (those need Windows to ask Yes). Returns dict(kind, name, path, location) or None."""
    # [1.12.2] only Sentinel's own entries (the word "sentinel" in someone else's path is not ours)
    sent = [i for i in (items or []) if _own_startup(i.get("Name", ""), i.get("Command", ""))]
    if len(sent) < 2:
        return None
    sub = ("Microsoft", "Windows", "Start Menu", "Programs", "Startup")
    def kind(it):
        loc = str(it.get("Location", "")).lower()
        if loc == "startup":
            return 0, "folder", str(Path(appdata, *sub, str(it.get("Name", ""))))
        if loc.startswith("hku") or loc.startswith("hkcu"):
            return 1, "user_run", ""
        if loc == "common startup":
            return 2, "admin_file", str(Path(programdata, *sub, str(it.get("Name", ""))))
        if loc.startswith("hklm"):
            return 3, "admin_run", ""
        return 9, "unknown", ""
    ranked = sorted((kind(i) + (i,) for i in sent), key=lambda t: t[0])
    rank, k, path, it = ranked[0]
    if k == "unknown":
        return None
    return {"kind": k, "name": str(it.get("Name", "")), "path": path, "location": str(it.get("Location", ""))}


def fix_startup_duplicate(dup, backup_dir):
    """Set aside one duplicate start entry, keeping a backup. Returns a plain-words result."""
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    if dup["kind"] == "folder":
        import shutil as _sh
        _sh.move(dup["path"], str(backup_dir / Path(dup["path"]).name))
        return "Fixed: Sentinel now starts once. (Undo: move the shortcut back from app\\data\\startup_backup.)"
    if dup["kind"] == "user_run":
        import winreg
        key = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            val, _t = winreg.QueryValueEx(k, dup["name"])
            (backup_dir / "run_entry.txt").write_text(f"{dup['name']}\n{val}\n", encoding="utf-8")
            winreg.DeleteValue(k, dup["name"])
        return "Fixed: Sentinel now starts once. (The removed entry is saved in app\\data\\startup_backup\\run_entry.txt.)"
    if dup["kind"] == "admin_file":
        b = str(backup_dir).replace("'", "''")
        _launch_admin_window(f"Move-Item -LiteralPath '{dup['path']}' -Destination '{b}'; Write-Host 'Done: Sentinel now starts once.'")
        return "Windows will ask you Yes; then Sentinel starts once."
    if dup["kind"] == "admin_run":
        n = dup["name"].replace("'", "''")
        _launch_admin_window("$k='HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Run'; "
                             f"(Get-ItemProperty $k).'{n}' | Out-File -FilePath '{str(backup_dir)}\\run_entry_all_users.txt'; "
                             f"Remove-ItemProperty -Path $k -Name '{n}'; Write-Host 'Done: Sentinel now starts once.'")
        return "Windows will ask you Yes; then Sentinel starts once."
    return "Could not tell which entry to remove; nothing changed."


REPAIRS = [   # (button, what it does in plain words, the command run in an admin window the user can watch)
    ("Make a restore point",
     "Saves a snapshot of Windows settings so you can roll back if anything goes wrong later. Safe; takes a minute. "
     "Windows allows one per day. If System Restore is off for drive C, this turns it on first.",
     "Enable-ComputerRestore -Drive ($env:SystemDrive + '\\'); Checkpoint-Computer -Description 'Sentinel restore point' -RestorePointType MODIFY_SETTINGS; "
     "Write-Host 'Done. Restore points: Start > type Create a restore point > System Restore.'"),
    ("Repair Windows files (SFC)",
     "Checks every Windows system file and replaces broken ones from Windows' own copies. Safe; 5 to 20 minutes. "
     "Make a restore point first.",
     "sfc /scannow"),
    ("Repair the Windows image (DISM)",
     "Fixes the store SFC repairs from, using Windows Update. Use it when SFC says it could not fix everything. "
     "Safe; 10 to 30 minutes; needs internet.",
     "DISM /Online /Cleanup-Image /RestoreHealth"),
]


def _launch_admin_window(ps_cmd):
    """Open a visible PowerShell window as admin (Windows asks the user Yes/No) that stays open."""
    import subprocess as _sp
    inner = ps_cmd.replace("'", "''")
    _sp.Popen([_sys_exe("WindowsPowerShell", "v1.0", "powershell.exe"), "-NoProfile", "-Command",
               f"Start-Process powershell -Verb RunAs -ArgumentList '-NoExit','-Command','{inner}'"],
              creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0))


def _settings_window(cfg, report):
    """Runs on the Panel's own Tk thread (via state['panel_call'])."""
    import tkinter as tk
    from tkinter import messagebox
    w = tk.Toplevel()
    w.title("Sentinel settings")
    w.attributes("-topmost", True)
    w.resizable(False, False)
    BG, FG, DIM = "#121417", "#d7dde2", "#8b949e"
    w.configure(bg=BG)
    def head(t):
        tk.Label(w, text=t, bg=BG, fg=FG, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x", padx=14, pady=(10, 2))
    def note(t):
        tk.Label(w, text=t, bg=BG, fg=DIM, font=("Segoe UI", 8), anchor="w", justify="left", wraplength=360).pack(fill="x", padx=14)

    head("Looks")
    lv = tk.StringVar(value=current_choice(cfg, LOOKS, "looks", "Balanced"))
    fr = tk.Frame(w, bg=BG); fr.pack(fill="x", padx=14)
    def set_looks():
        apply_choice(cfg, LOOKS, lv.get(), "looks")
        report(f"Looks: {lv.get()} (the Panel redraws next time it opens)")
    for n in LOOKS:
        tk.Radiobutton(fr, text=n, value=n, variable=lv, command=set_looks, bg=BG, fg=FG, selectcolor=BG,
                       activebackground=BG, activeforeground=FG).pack(side="left")
    note("Pretty = glass + animation. Balanced = dark + animation. Lite = no animation, least power.")

    head("Updates")
    av = tk.BooleanVar(value=bool(cfg.get("auto_update", True)))
    def set_auto():
        save_setting(cfg, "auto_update", bool(av.get()))
        report("Automatic updates " + ("ON" if av.get() else "OFF"))
    tk.Checkbutton(w, text="Update Sentinel automatically (signed updates only)", variable=av, command=set_auto,
                   bg=BG, fg=FG, selectcolor=BG, activebackground=BG, activeforeground=FG).pack(anchor="w", padx=14)

    head("Alerts")
    sv = tk.StringVar(value=current_choice(cfg, SENSITIVITY, "sensitivity", "Normal"))
    fr2 = tk.Frame(w, bg=BG); fr2.pack(fill="x", padx=14)
    def set_sens():
        v = apply_choice(cfg, SENSITIVITY, sv.get(), "sensitivity")
        report(f"Alerts: {sv.get()} (GPU warns at {v['gpu_temp_warn']} C, CPU at {v['cpu_temp_warn']} C)")
    for n in SENSITIVITY:
        tk.Radiobutton(fr2, text=n, value=n, variable=sv, command=set_sens, bg=BG, fg=FG, selectcolor=BG,
                       activebackground=BG, activeforeground=FG).pack(side="left")
    note("Calm = fewer alerts. Watchful = warns earlier, before things get hot or full.")

    head("Start with Windows")
    swv = tk.BooleanVar(value=bool(cfg.get("start_with_windows", True)))
    def set_sw():
        save_setting(cfg, "start_with_windows", bool(swv.get()))
        try:
            ensure_one_start(cfg)
        except Exception as e:
            report(f"Could not change start-up: {e}")
            return
        report("Sentinel starts when you log in" if swv.get() else "Sentinel no longer starts at login")
    tk.Checkbutton(w, text="Start Sentinel when I log in", variable=swv, command=set_sw,
                   bg=BG, fg=FG, selectcolor=BG, activebackground=BG, activeforeground=FG).pack(anchor="w", padx=14)
    note("Sentinel keeps exactly one start-up entry itself, so it never starts twice.")

    head("Repair tools")
    note("Each one explains itself first. Windows then asks you Yes before anything changes, "
         "and the work runs in a window you can watch.")
    for title, why, cmd in REPAIRS:
        def go(t=title, y=why, c=cmd):
            if messagebox.askyesno(t, y + "\n\nStart it now?", parent=w):
                try:
                    _launch_admin_window(c)
                    report(f"{t}: started in its own window (Windows asked you first).")
                except Exception as e:
                    report(f"{t}: could not start ({e})")
        tk.Button(w, text=title, command=go, bg="#1b2026", fg=FG, relief="flat", anchor="w"
                  ).pack(fill="x", padx=14, pady=2)
    tk.Button(w, text="Close", command=w.destroy, bg="#232a31", fg=FG, relief="flat").pack(pady=(10, 12))



# [1.12 ONE START] Sentinel owns its own login entry, so it can never be set up twice.
RUN_NAME = "Lkey Sentinel"


def plan_one_start(want, hkcu_run, hklm_run, startup_files, cmd):
    """Pure plan. hkcu_run/hklm_run: {name: command}; startup_files: names in the user's Startup
    folder. Returns a list of steps: ("set_run", name, cmd) / ("del_run", name) / ("move_lnk", file).
    Rule: exactly one way in. All-users entries (HKLM) can't be changed without Windows' Yes, so
    when one exists it counts as the one, and Sentinel adds nothing of its own."""
    # [1.12.2] ONLY Sentinel's own entries. 1.12.1 matched the word "sentinel" anywhere, so on Dec 15 it
    # removed OneDrive's start-up entry in a Windows account named "SentinelTest" (its path held the
    # name), and it would remove other products named Sentinel (SentinelOne). Now: our entry name, or a
    # command that runs lkey_sentinel.py / START_SENTINEL.bat; shortcuts named Lkey Sentinel or Sentinel.
    own_entry = lambda n, v: not str(n).lower().endswith(".lnk") and _own_startup(n, v)
    own_lnk = lambda f: str(f).strip().lower().endswith(".lnk") and _own_startup(f)
    steps = []
    lm = [n for n, v in hklm_run.items() if own_entry(n, v)]
    cu = [n for n, v in hkcu_run.items() if own_entry(n, v)]
    lnks = [f for f in startup_files if own_lnk(f)]
    for f in lnks:                                   # shortcuts are never the kept one
        steps.append(("move_lnk", f))
    keep_cu = want and not lm
    for n in cu:
        if not (keep_cu and n == RUN_NAME):
            steps.append(("del_run", n))
    if keep_cu and hkcu_run.get(RUN_NAME) != cmd:
        steps.append(("set_run", RUN_NAME, cmd))
    return steps


def _is_installed_copy():
    """Only the installed kit manages login (a test or release folder copy never touches it)."""
    here = Path(__file__).resolve().parent
    return (here / "INSTALL.bat").exists() and here.name != "_try"


def ensure_one_start(cfg, log=None):
    """Make login match the setting: one entry when on, none of Sentinel's when off. Backups kept."""
    if os.name != "nt" or not _is_installed_copy():
        return []
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    def read(root):
        out = {}
        try:
            with winreg.OpenKey(root, key) as k:
                i = 0
                while True:
                    try:
                        n, v, _ = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    out[n] = str(v)
                    i += 1
        except OSError:
            pass
        return out
    sdir = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    try:
        files = [f.name for f in sdir.iterdir() if f.is_file()]
    except Exception:
        files = []
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    cmd = f'"{pyw if pyw.exists() else exe}" "{Path(__file__).resolve()}" --tray'
    cu = read(winreg.HKEY_CURRENT_USER)
    steps = plan_one_start(bool(cfg.get("start_with_windows", True)), cu,
                           read(winreg.HKEY_LOCAL_MACHINE), files, cmd)
    bk = CFG.parent / "startup_backup"
    done = []
    for st in steps:
        try:
            bk.mkdir(parents=True, exist_ok=True)
            if st[0] == "move_lnk":
                import shutil as _sh
                _sh.move(str(sdir / st[1]), str(bk / st[1]))
            elif st[0] == "del_run":
                with open(bk / "run_entries.txt", "a", encoding="utf-8") as fh:
                    fh.write(f"{st[1]}\t{cu.get(st[1], '')}\n")
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, st[1])
            elif st[0] == "set_run":
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.SetValueEx(k, st[1], 0, winreg.REG_SZ, st[2])
            done.append(st[0] + ":" + st[1])
        except Exception as e:
            done.append(f"{st[0]}:{st[1]} failed ({e})")
    if done:
        life_log("one_start", steps=";".join(done))
    return done


def _diagnose(cfg=None):
    """Return (headline, [lines]) — what is wrong, in plain words, with a
    cure attached to every finding. Observes only; never acts."""
    cfg = cfg or {}
    findings, notes = [], []
    s = {}
    try:
        s = sample()
    except Exception:
        pass

    # --- the vitals, judged against honest thresholds ---
    ram = s.get("ram")
    if isinstance(ram, (int, float)) and ram >= 90:
        findings.append((
            f"Memory is nearly full ({ram:.0f}%)",
            "Windows starts swapping to disk, which is what makes everything "
            "feel sticky. Close what you are not using, or see the heavy "
            "processes below."))
    vram = s.get("vram")
    if isinstance(vram, (int, float)) and vram >= 90:
        findings.append((
            f"Video memory is nearly full ({vram:.0f}%"
            + (f", {s.get('vram_used_gb')}/{s.get('vram_total_gb')} GB" if s.get("vram_total_gb") else "")
            + ")",
            "Games and AI models fall back to system RAM when VRAM runs out, "
            "which causes stutter. Lower texture quality, or unload a resident "
            "AI model (ollama stop <model>)."))
    gt = s.get("gpu_temp")
    if isinstance(gt, (int, float)) and gt >= 83:
        findings.append((
            f"The graphics card is hot ({gt:.0f}\u00b0C)",
            "It will throttle itself to protect the hardware, and that shows up "
            "as sudden frame drops. Check case airflow and dust in the GPU fans."))
    ct = s.get("cpu_temp")
    if isinstance(ct, (int, float)) and ct >= 90:
        findings.append((
            f"The processor is hot ({ct:.0f}\u00b0C)",
            "It will slow itself down to stay safe. Usually dust in the cooler "
            "or dried thermal paste."))

    # --- the heavy processes, named and explained ---
    rows = _doctor_procs()
    known = []
    for name, cpu, gb in rows:
        key = (name or "").lower()
        if key in _DOCTOR_HEAVY and (cpu >= 5 or gb >= 1.5):
            what, cure = _DOCTOR_HEAVY[key]
            known.append((f"{what} ({name}: {cpu:.0f}% CPU, {gb:.1f} GB)", cure))
    findings.extend(known)
    if rows:
        notes.append("Heaviest right now: " + ", ".join(
            f"{n} {c:.0f}%/{g:.1f}GB" for n, c, g in rows[:4]))

    # --- our own footprint, honestly reported ---
    try:
        import psutil, os as _os
        me = psutil.Process(_os.getpid())
        notes.append(f"Sentinel itself: {me.memory_info().rss/1e6:.0f} MB "
                     f"(we watch the machine; we do not weigh on it)")
    except Exception:
        pass

    # --- disk pressure: the quiet cause of 'everything hangs' ---
    try:
        import psutil
        du = psutil.disk_usage("C:\\" if _os_name_is_nt() else "/")
        if du.percent >= 92:
            findings.append((
                f"The system drive is nearly full ({du.percent:.0f}%)",
                "Windows needs free space for its page file and temp files. "
                "Below about 10% free, everything slows down. Clear space or "
                "move large folders to another drive."))
    except Exception:
        pass

    if not findings:
        head = "\u2705 Nothing is wrong that I can see."
        notes.insert(0, "Vitals are inside honest thresholds and no heavy "
                        "background process is competing with you.")
    elif len(findings) == 1:
        head = "\u26a0\ufe0f One thing is slowing this machine down."
    else:
        head = f"\u26a0\ufe0f {len(findings)} things are slowing this machine down."

    lines = []
    for what, cure in findings:
        lines.append(f"\u2022 {what}")
        lines.append(f"   \u2192 {cure}")
    if notes:
        lines.append("")
        lines.extend(notes)
    return head, lines


def _os_name_is_nt():
    import os as _os
    return _os.name == "nt"


def doctor_text(cfg=None):
    """One printable diagnosis. Never raises."""
    try:
        head, lines = _diagnose(cfg)
        return head + ("\n" + "\n".join(lines) if lines else "")
    except Exception as e:
        return f"Doctor could not finish ({e.__class__.__name__}: {e})"


def run_tray(cfg):
    """[BEACON] The tray IS the status: an orb wearing the Honest Alert's
    colour truth. Monk-minimal menu — Show Panel (left-click default) and
    Quit. Tooltip carries a SHORT state word only; the old long status
    line stretched the taskbar. Every tool the menu used to carry now
    lives as a Panel button: nothing shipped was lost, it moved indoors."""
    import pystray
    import threading
    try:   # [SELF-HEAL] own taskbar identity — the orb, not Python's icon
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "Lkey.Sentinel")
    except Exception:
        pass
    _heal_shortcut()   # [SELF-HEAL] a shortcut that wears its own face
    animate = bool(cfg.get("beacon_animate", True))
    frames = _beacon_frames(animate=animate)
    state = {"stop": False, "panel_alive": False, "panel_lift": False}

    def report(m):
        _BEACON["last"] = m

    # ---- the kept tools (moved from menu to Panel buttons) ----
    def act_screenshot():                 # [EYES-V2] all screens + reveal + telegram
        def _do():
            try:
                from PIL import ImageGrab
                import os
                import subprocess
                from datetime import datetime
                shots = os.path.join(os.path.expanduser("~"),
                                     "Pictures", "Lkey_Screenshots")
                os.makedirs(shots, exist_ok=True)
                _drop_safety_note(shots)
                fname = os.path.join(
                    shots, f"Sentinel_SS_{datetime.now():%Y%m%d_%H%M%S}.png")
                try:
                    ImageGrab.grab(all_screens=True).save(fname)
                except TypeError:
                    ImageGrab.grab().save(fname)   # older PIL: primary only
                report(f"\U0001f4f8 Saved: {os.path.basename(fname)}")
                try:   # reveal in Explorer with the new file selected
                    subprocess.Popen(
                        [_win_exe("explorer.exe"), "/select,", os.path.normpath(fname)])
                except Exception:
                    pass
                if send_telegram_photo(fname,
                                       f"\U0001f4f8 {machine_label()} screenshot"):
                    report(_BEACON["last"] + " + sent to Telegram")
            except Exception as _e:
                report(f"Screenshot failed: {_e}")
        threading.Thread(target=_do, daemon=True).start()

    def act_open_caps():                  # [EYES-V2]
        import os as _os
        import subprocess as _sp
        d = _os.path.join(_os.path.expanduser("~"),
                          "Pictures", "Lkey_Screenshots")
        try:
            _os.makedirs(d, exist_ok=True)
            if hasattr(_os, "startfile"):
                _os.startfile(d)
            else:
                _sp.Popen([_win_exe("explorer.exe"), d])
        except Exception as _e:
            report(f"Could not open captures: {_e}")

    def act_free_mem():
        def _do():
            try:
                free_browser_tabs(dry_run=False, notify=report)
            except Exception as _e:
                report(f"Free memory failed: {_e}")
        threading.Thread(target=_do, daemon=True).start()

    def act_settings():                    # [1.12 SETTINGS] opens on the Panel's own thread
        state["panel_call"] = lambda: _settings_window(cfg, report)
        _open_panel(state, cfg, actions)
        report("\u2699 opening Settings\u2026")

    def act_explain():                     # [1.11 EXPLAIN MY PC]
        def _do():
            try:
                report("\U0001f50e reading updates, start-up programs and crashes\u2026")
                _t = explain_my_pc()
                heads = [b.split("\n")[1] for b in _t.split("\n\n") if "\n" in b]
                report(" | ".join(heads)[:900])
                print("\n" + _t + "\n")
                try:
                    _f = CFG.parent / "explain_my_pc.txt"
                    _f.parent.mkdir(parents=True, exist_ok=True)
                    _f.write_text("SENTINEL - EXPLAIN MY PC  (" + datetime.now().strftime("%Y-%m-%d %H:%M")
                                  + ")\nRead-only: nothing on this PC was changed.\n\n" + _t, encoding="utf-8")
                    os.startfile(str(_f))          # [1.11.1] open the full cards in a window to read
                except (OSError, AttributeError):
                    pass
            except Exception as _e:
                report(f"Explain failed: {_e}")
        threading.Thread(target=_do, daemon=True).start()

    def act_toggle_auto_update():      # [1.10 EASY SETTINGS]
        on = not cfg.get("auto_update", True)
        save_setting(cfg, "auto_update", on)
        report("\U0001f504 Automatic updates are now " + ("ON. Sentinel will keep itself up to date." if on
               else "OFF. Press 'Check for updates' whenever you want one."))
        if on:
            act_check_updates()

    def act_check_updates():
        def _do():
            try:
                from sentinel_updater import check_for_updates
                check_for_updates(notify=report, apply=True)
            except Exception as _e:
                report(f"Update check failed: {_e}")
        threading.Thread(target=_do, daemon=True).start()

    def act_doctor():                     # [PERF DOCTOR]
        def _do():
            try:
                report("\U0001fa7a reading the machine\u2026")
                _t = doctor_text(cfg)
                report(_t[:900])
                print("\n" + _t + "\n")
            except Exception as _e:
                report(f"Doctor failed: {_e}")
        threading.Thread(target=_do, daemon=True).start()

    actions = {
        "\U0001fa7a What's wrong?": act_doctor,
        "\U0001f50e Explain my PC": act_explain,
        "\u2699 Settings & repairs": act_settings,
        "\U0001f4f8 Screenshot": act_screenshot,
        "Open captures": act_open_caps,
        "Free memory (safe)": act_free_mem,
        "Check for updates": act_check_updates,
        "Auto updates on/off": act_toggle_auto_update,
    }

    def _quit(icon, item):
        state["stop"] = True
        state["panel_alive"] = False
        beat("stopped", force=True)     # [v470t BEAT] quit by hand: said, so Lkey never reads it as a death
        icon.stop()

    def _show_panel(icon=None, item=None):
        _open_panel(state, cfg, actions)

    # menu: choice AND fluidity — every Panel tool lives here too, short
    # labels only; the long status line that stretched the taskbar stays
    # gone. Built from the SAME actions dict as the Panel buttons: one
    # source of truth, change once, both surfaces update.
    _menu_items = [pystray.MenuItem("Show Panel", _show_panel, default=True)]
    for _lbl, _fn in actions.items():
        if _fn is act_toggle_auto_update:   # [1.10] the tray shows a tick when it's on
            _menu_items.append(pystray.MenuItem("Auto updates", lambda *a: act_toggle_auto_update(),
                                                checked=lambda item: bool(cfg.get("auto_update", True))))
            continue
        _menu_items.append(pystray.MenuItem(_lbl, (lambda f: (lambda *a: f()))(_fn)))
    _menu_items.append(pystray.MenuItem("Quit", _quit))
    icon = pystray.Icon(
        "Sentinel", frames["green"][0], "Sentinel — calm",
        menu=pystray.Menu(*_menu_items))

    def _animate():
        i = 0
        shown = None
        while not state["stop"]:
            # [SINGLE INSTANCE] a second launch left a poke — show the Panel
            try:
                _pk = _poke_path()
                if _pk.exists():
                    _pk.unlink()
                    _show_panel()
            except Exception:
                pass
            st = beacon_state()
            seq = frames[st]
            if animate:
                icon.icon = seq[i % len(seq)]
                i += 1
            elif st != shown:
                icon.icon = seq[0]        # static law: swap ONLY on change
            if st != shown:
                icon.title = f"Sentinel — {_BEACON_WORD[st]}"
                shown = st
            time.sleep(0.12 if animate else 0.5)

    def _watch():
        # [WATCH_SUPERVISOR] lives in supervise() now (module level, with its poles): the tray and
        # the console run the same guarded loop. [v470t BEAT] The body that stood here carried a
        # stray placeholder line from an older splice; it went with it.
        supervise(cfg, report, lambda: state["stop"])
    threading.Thread(target=_watch, daemon=True).start()
    threading.Thread(target=_animate, daemon=True).start()
    icon.run()                            # must own the main thread on Windows


# ---------------------------------------------------------------
# [SINGLE INSTANCE] one Sentinel, poked awake — never a second copy
# ---------------------------------------------------------------
def _poke_path():
    try:
        return CFG.parent / ".sentinel_poke"
    except Exception:
        return Path(__file__).resolve().parent / ".sentinel_poke"


def _other_sentinel_running():
    """[1.12.1] True if a Sentinel already owns the single-instance mutex. Only LOOKS
    (OpenMutexW), never creates it, so this start can still take it later."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        _k32 = ctypes.windll.kernel32
        h = _k32.OpenMutexW(0x00100000, False, "Lkey.Sentinel.SingleInstance")   # SYNCHRONIZE
        if h:
            _k32.CloseHandle(h)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _apply_staged_on_start(popen=None):
    """[1.12.1 AUDIT] True = an update was applied and a fresh Sentinel was started
    from the new files; this process should exit. False = carry on as usual."""
    try:
        if not (ROOT / "update_staged").exists():
            return False
        if _other_sentinel_running():
            life_log("update_wait", why="another Sentinel is running; the staged update applies at its next start")
            return False
        from sentinel_updater import apply_staged_update

        def _say(m):
            life_log("update", msg=m)
            try:
                print(m)
            except Exception:  # noqa: BLE001 -- pythonw: no console
                pass
        if not apply_staged_update(notify=_say):
            return False
        if "--no-relaunch" in sys.argv:
            return False
        import subprocess
        cmd = [sys.executable, str(Path(__file__).resolve())] + [a for a in sys.argv[1:] if a != "--new"]
        (popen or subprocess.Popen)(cmd, cwd=str(ROOT), close_fds=True,
                                    creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        life_log("update_restart", argv=" ".join(cmd[2:]))
        return True
    except Exception as e:  # noqa: BLE001
        life_log("update_error", error=e)
        return False


def _single_instance_guard():
    """True = we are the first Sentinel, carry on. False = one is already
    watching; we poked it to show its Panel and should exit quietly.

    Named mutex, not a lockfile — the OS drops it however the process
    ends, so there is no stale lock to strand the next launch."""
    import os as _os
    if _os.name != "nt" or "--new" in sys.argv:
        return True
    try:
        import ctypes
        _k32 = ctypes.windll.kernel32
        _k32.CreateMutexW(None, False, "Lkey.Sentinel.SingleInstance")
        if _k32.GetLastError() == 183:          # ERROR_ALREADY_EXISTS
            try:
                _poke_path().write_text(str(time.time()), encoding="utf-8")
            except OSError:
                pass
            return False
    except Exception:
        pass                                    # never block a launch on this
    return True


def main():
    if "--selftest" in sys.argv:          # [v470t BEAT] the offline poles: no Windows, no Telegram, no .env
        sys.exit(0 if selftest() else 1)
    # [1.12.1 AUDIT Dec 14] apply a staged update only on a real start, only when no other
    # Sentinel is running, write the result to life.log (pythonw has no console), then
    # start again so the NEW code runs. Never blocks startup if it fails.
    if not any(f in sys.argv for f in ("--once", "--explain", "--doctor", "--watchdog")):
        if _apply_staged_on_start():
            return
    cfg = load_cfg()
    if "--once" in sys.argv:
        s = sample()
        print("🛡️ " + fmt(s))
        a = evaluate(s, cfg)
        for lvl, msg in a:
            print(f"  ⚠️ {msg}")
        if not a:
            print("  ✅ all readings in the safe zone")
        return
    if "--explain" in sys.argv:        # [1.11 EXPLAIN MY PC] read-only, prints the three cards
        print(explain_my_pc())
        return
    if "--doctor" in sys.argv:         # [PERF DOCTOR]
        print(doctor_text(cfg))
        return
    if "--watchdog" in sys.argv:       # [1.9.5 I23] the scheduled task's call: start only if dead
        print(run_watchdog()[1])
        return
    if not _single_instance_guard():   # [SINGLE INSTANCE]
        print("Sentinel is already watching — poked it to show its Panel.")
        life_log("second_copy_refused", argv=" ".join(sys.argv[1:]))
        return
    install_crash_hooks()              # [1.9.5 I22]
    life_log("start", argv=" ".join(sys.argv[1:]), python=sys.version.split()[0], exe=sys.executable)
    start_hang_guard()                 # [1.9.5 HANG GUARD]
    try:
        ensure_one_start(cfg)          # [1.12 ONE START] never set up twice, for anyone
    except Exception as e:
        life_log("one_start_failed", err=str(e)[:120])
    _threading.Thread(target=_auto_update_loop, args=(cfg,), daemon=True).start()   # [1.10 AUTO UPDATE]
    if "--tray" in sys.argv:
        try:
            run_tray(cfg)
            return
        except Exception as e:
            print(f"(tray unavailable: {e} — running in console instead)")
    supervise(cfg, print, lambda: False)   # [v470t BEAT] the console watch is guarded too


# ---------------------------------------------------------------
# [v470t BEAT] the poles: python lkey_sentinel.py --selftest
# Offline, in a temp folder: no Windows, no tray, no Telegram, and never
# the .env (an audit hook watches every file the poles open).
# ---------------------------------------------------------------
def selftest():
    import hashlib
    import inspect
    import shutil
    import tempfile
    fails, n, opened = [], [0], []

    def pole(name, ok, why=""):
        n[0] += 1
        print(("ok    " if ok else "FAIL  ") + name + (("  -- " + str(why)[:160]) if why and not ok else ""))
        if not ok:
            fails.append(name)

    def _audit(event, args):
        if event == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
            nm = os.path.basename(os.fsdecode(args[0])).lower()
            if nm.startswith(".env") or "private" in nm:
                opened.append(nm)
    try:
        sys.addaudithook(_audit)
    except Exception:  # noqa: BLE001
        pass
    g = globals()
    keep = {k: g[k] for k in ("send_telegram", "machine_label", "sample", "_running_procs", "detect_crashes",
                              "evaluate", "write_blackbox", "memory_hogs", "HEARTBEAT_EVERY")}
    keep_beat, keep_sleep, keep_lad = dict(_BEAT), time.sleep, os.environ.get("LOCALAPPDATA")
    tmp = Path(tempfile.mkdtemp(prefix="sentinel_beat_"))
    os.environ["LOCALAPPDATA"] = str(tmp)
    sent, said = [], []
    try:
        bp = beat_path()
        pole("1 [v470t BEAT] the beat lives in LOCALAPPDATA/Lkey/Sentinel/heartbeat.json",
             bp == tmp / "Lkey" / "Sentinel" / "heartbeat.json", bp)

        def read_beat():
            return json.loads(bp.read_text(encoding="utf-8"))
        _BEAT.update(started=None, passes=0, restarts=0, last_error="", last_error_at=0.0, at=0.0, state=None)
        wrote = beat("watching", force=True)
        b = read_beat()
        want = {"who", "state", "ts", "local", "pid", "started", "passes", "restarts", "last_error",
                "last_error_at", "every", "code", "version"}
        mine = hashlib.md5(Path(__file__).read_bytes(), usedforsecurity=False).hexdigest()[:8]
        pole("2 [v470t BEAT] the first beat carries every field, this pid and the running code's md5",
             wrote and set(b) == want and b["state"] == "watching" and b["pid"] == os.getpid()
             and b["code"] == mine and abs(b["ts"] - time.time()) < 5, sorted(b))
        pole("3 [v470t BEAT] a watching beat inside HEARTBEAT_EVERY is skipped: no file churn",
             beat("watching") is False and read_beat()["ts"] == b["ts"])
        wrote = beat("restarting", fault=ValueError("driver reset"), force=True)
        b = read_beat()
        pole("4 [v470t BEAT] a fault is written at once: restarting, counted, its type and words",
             wrote and b["state"] == "restarting" and b["restarts"] == 1
             and b["last_error"] == "ValueError: driver reset" and b["last_error_at"] > 0, b)
        seen, real_replace = [], os.replace

        def spy(src, dst):
            seen.append((str(src), str(dst)))
            return real_replace(src, dst)
        os.replace = spy
        try:
            beat("restarting", fault=ValueError("driver reset"), force=True)
        finally:
            os.replace = real_replace
        tmpf = bp.with_name(bp.name + ".tmp")
        pole("5 [v470t BEAT] the write is atomic: a whole temp file, then one rename onto the beat",
             seen == [(str(tmpf), str(bp))] and not tmpf.exists(), seen)
        fake = "".join(("1234", "56789:", "AA", "q" * 34))     # never whole in this file: Lkey's push gate reads it
        beat("restarting", fault=OSError("https://api.telegram.org/bot%s/sendMessage failed" % fake), force=True)
        b = read_beat()
        pole("6 [v470t BEAT] a key-shaped string in a fault never reaches the beat",
             fake not in json.dumps(b) and "[hidden]" in b["last_error"], b["last_error"])
        (tmp / "blocker").write_text("a file where a folder should be", encoding="utf-8")
        os.environ["LOCALAPPDATA"] = str(tmp / "blocker")
        try:
            pole("7 [v470t BEAT] a beat that can't be written says False and never raises",
                 beat("restarting", fault=ValueError("x"), force=True) is False)
        except Exception as e:  # noqa: BLE001
            pole("7 [v470t BEAT] a beat that can't be written says False and never raises", False, e)
        os.environ["LOCALAPPDATA"] = str(tmp)
        g.update(send_telegram=lambda text: sent.append(text) or True, machine_label=lambda: "pole-pc",
                 sample=lambda: {"t": "00:00:00", "cpu": 1.0, "ram": 10.0}, _running_procs=lambda: {},
                 detect_crashes=lambda *a, **k: None, evaluate=lambda *a, **k: [],
                 write_blackbox=lambda *a, **k: None, memory_hogs=lambda top=5: [], HEARTBEAT_EVERY=0)
        time.sleep = lambda s: None
        _BEAT.update(started=None, passes=0, restarts=0, last_error="", last_error_at=0.0, at=0.0, state=None)
        bp.unlink()

        def upto(k):
            laps = [0]

            def stop():
                laps[0] += 1
                return _BEAT["passes"] >= k or laps[0] > 40     # a cap: a pole never hangs
            return stop
        watch(dict(DEFAULTS), notify=said.append, stop=lambda: True, announce=False)
        b0 = read_beat() if bp.exists() else {}
        watch(dict(DEFAULTS), notify=said.append, stop=upto(3), announce=True)
        b = read_beat()
        pole("8 [v470t BEAT] watch() beats at its start, before any pass, then from inside its loop once per pass",
             b0.get("state") == "watching" and b0.get("passes") == 0
             and b["state"] == "watching" and b["passes"] == 3 and b["restarts"] == 0, (b0, b))
        pole("9 [v470t BEAT] its first start sends the startup ping, once",
             len(sent) == 1 and "now watching pole-pc" in sent[0], sent)
        watch(dict(DEFAULTS), notify=said.append, stop=upto(4), announce=False)
        pole("10 [v470t BEAT] a restart sends no startup ping: a fault that repeats never floods the phone",
             len(sent) == 1, sent)

        def runner(script):
            calls, box = [], {"stop": False}

            def run(cfg, notify, stop, announce):
                calls.append(announce)
                step = script[len(calls) - 1] if len(calls) <= len(script) else "stop"
                if step == "throw":
                    raise ValueError("driver reset")
                if step == "stop":
                    box["stop"] = True
            return run, calls, box                     # a step "return" is a clean return
        said.clear()
        naps = []
        _BEAT.update(restarts=0, last_error="", last_error_at=0.0)
        run, calls, box = runner(["throw", "stop"])
        r = supervise({}, said.append, lambda: box["stop"], run=run, nap=naps.append)
        b = read_beat()
        pole("11 [v470t BEAT] a throw restarts the watch: said where Sentinel reports, and written into the beat",
             r == "stopped" and calls == [True, False] and naps == [1] * 15
             and any("the watch stopped (ValueError: driver reset)" in s and "restarting in 15s" in s
                     for s in said)
             and b["restarts"] == 1 and b["last_error"] == "ValueError: driver reset", (r, calls, len(naps), said))
        said.clear()
        run, calls, box = runner(["return", "stop"])
        supervise({}, said.append, lambda: box["stop"], run=run, nap=lambda s: None)
        pole("12 [v470t BEAT] a clean return is a fault too: said, and the watch starts again",
             calls == [True, False] and any("ended on its own" in s for s in said), said)
        rounds = []
        run, calls, box = runner(["throw"] * 5 + ["stop"])
        supervise({}, lambda m: None, lambda: box["stop"], run=run, nap=lambda s: rounds.append(len(calls)))
        per = [rounds.count(i) for i in range(1, 6)]
        pole("13 [v470t BEAT] it backs off 15, 30, 60, 120, 120 s, and never gives up",
             per == [15, 30, 60, 120, 120] and calls == [True, False, False, False, False, False], per)
        run, calls, box = runner(["throw"] * 9)
        ticks = []

        def nap3(s):
            ticks.append(s)
            if len(ticks) == 3:
                box["stop"] = True
        r = supervise({}, lambda m: None, lambda: box["stop"], run=run, nap=nap3)
        pole("14 [v470t BEAT] a stop during the back-off ends it at once",
             r == "stopped" and len(ticks) == 3 and len(calls) == 1, (r, ticks, calls))
        src = inspect.getsource(run_tray)
        q = src[src.index("def _quit"):]
        q = q[:q.index("def _show_panel")]
        pole("15 [v470t BEAT] the tray's watch thread runs the guarded loop, and Quit says so before the orb stops",
             'supervise(cfg, report, lambda: state["stop"])' in src
             and 0 <= q.find('beat("stopped", force=True)') < q.find("icon.stop()"))
        whole = Path(__file__).read_text(encoding="utf-8")
        pole("16 [v470t BEAT] no stray placeholder line is left in the code",
             _re.search(r"(?m)^[ \t]*__[A-Z][A-Z_]*__[ \t]*$", whole) is None)
        pole("17 [v470t BEAT] the console watch runs the guarded loop too",
             "supervise(cfg, print, lambda: False)" in inspect.getsource(main))
        beat("stopped", force=True)
        pole("18 [v470t BEAT] a Quit beat says stopped, so Lkey never reads it as a death",
             read_beat()["state"] == "stopped")
        del os.environ["LOCALAPPDATA"]
        home = (Path(os.path.join(os.path.expanduser("~"), "AppData", "Local")) / "Lkey" / "Sentinel"
                / "heartbeat.json") if os.name == "nt" else ROOT / "app" / "data" / "sentinel_heartbeat.json"
        pole("19 [v470t BEAT] with no LOCALAPPDATA: ~/AppData/Local on Windows, app/data elsewhere",
             beat_path() == home, beat_path())
    finally:
        g.update(keep)
        time.sleep = keep_sleep
        _BEAT.clear()
        _BEAT.update(keep_beat)
        if keep_lad is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = keep_lad
        shutil.rmtree(tmp, ignore_errors=True)
    # ---- [A2 HONEST DANGER] poles: red only before failure, busy is amber, one alert per episode
    keep_streak = dict(_BREACH_STREAK)
    try:
        cfg = dict(DEFAULTS)
        need = int(cfg["sustain_samples"])

        def run_seq(samples, base=None):
            _BREACH_STREAK.clear()
            out = []
            for s_ in samples:
                out = evaluate(s_, cfg, base)
            return out
        full = {"ram": 97.0, "vram": 98.0, "ram_used_gb": 31.0, "vram_used_gb": 7.9, "vram_total_gb": 8.6}
        a = run_seq([full] * need)
        pole("21 [A2] full RAM and VRAM alone are BUSY, never DANGER",
             a and all(l == "BUSY" for l, _ in a) and {m.split()[0] for _, m in a} == {"RAM", "VRAM"}, a)
        a = run_seq([dict(full, commit=96.5, commit_gb=40.1, commit_limit_gb=41.5)] * need)
        pole("22 [A2] commit at 96.5% of its limit, held, is DANGER (with GB evidence)",
             any(l == "DANGER" and m.startswith("Commit") and "40.1/41.5 GB" in m for l, m in a), a)
        a = run_seq([{"gpu_temp": 90}] * need)
        pole("23 [A2] an overheating GPU, held, is still DANGER", any(l == "DANGER" and m.startswith("GPU") for l, m in a), a)
        a = run_seq([{"commit": 99.0}] * (need - 1))
        pole("24 [A2] a blip shorter than sustain_samples never speaks", a == [], a)
        b = Baseline(None)
        for _ in range(3000):
            b.add({"ram": 96, "vram": 97})
        a = run_seq([full] * need, b)
        pole("25 [A2] a PC whose normal is 96-97% stays calm at 97-98% (own 95th percentile + 3)", a == [], a)
        a = run_seq([dict(full, ram=99.9)] * need, b)
        pole("26 [A2] ...and goes amber above its own normal", any(m.startswith("RAM") for _, m in a), a)
        g_ = AlertGate(reminder=3600)
        sp1, n1 = g_.decide([("DANGER", "Commit 96%"), ("BUSY", "RAM 97%")], 0)
        sp2, n2 = g_.decide([("DANGER", "Commit 97%"), ("BUSY", "RAM 98%")], 600)
        sp3, _ = g_.decide([("DANGER", "Commit 97%")], 3700)
        sp4, _ = g_.decide([("DANGER", "Commit 97%")], 9000)
        g_.decide([], 9005)
        sp5, _ = g_.decide([("DANGER", "Commit 96%")], 9010)
        pole("27 [A2] one alert per episode: speaks at start, silent at 10 min, one reminder at 1 h, then silent; "
             "a cleared condition can speak again",
             len(sp1) == 1 and len(n1) == 1 and not sp2 and not n2 and len(sp3) == 1 and "still" in sp3[0][1]
             and not sp4 and len(sp5) == 1, (sp1, n1, sp2, n2, sp3, sp4, sp5))
        b2 = Baseline(None)
        b2.add({"ram": 50}, today="2026-12-01")
        b2.add({"ram": 50}, today="2026-12-02")
        pole("28 [A2] the baseline forgets slowly: yesterday counts 6/7 after midnight",
             abs(b2.count("ram") - (1 * 6 / 7 + 1)) < 1e-9, b2.count("ram"))
        pole("29 [A2] commit_reading never raises and is None off Windows",
             (commit_reading() is None) if os.name != "nt" else (commit_reading() is None or len(commit_reading()) == 3))
        src = inspect.getsource(watch)
        pole("30 [A2] the watch uses the gate and the baseline, and BUSY never pings Telegram",
             "gate.decide(" in src and "evaluate(s, cfg, base)" in src and "send_telegram" in src
             and src.index("if speak:") < src.index("send_telegram(f\"🛡️ LKEY SENTINEL — {machine_name}"), None)
        # ---- [A3 HEAT] poles: no-driver heat signals
        a = run_seq([{"passive_limit": 88.0}] * need)
        pole("32 [A3] Windows passive-cooling the CPU (limit 88%), held, is DANGER",
             any(l == "DANGER" and m.startswith("CPU heat-throttle") and "88.0%" in m for l, m in a), a)
        a = run_seq([{"passive_limit": 100.0, "zone_temp": 99.0}] * (need + 5))
        pole("33 [A3] passive 100% and a hot-looking board zone never alarm (zones are logged only)", a == [], a)
        slow_n = int(cfg["slow_load_samples"])
        a = run_seq([{"cpu": 95.0, "cpu_perf": 60.0}] * slow_n)
        pole("34 [A3] busy 95% at 60% of rated speed for 60 s is amber 'slowing under load', never red",
             any(l == "BUSY" and m.startswith("CPU slowing under load") for l, m in a)
             and not any(l == "DANGER" for l, _ in a), a)
        a = run_seq([{"cpu": 95.0, "cpu_perf": 60.0}] * (slow_n - 1))
        pole("35 [A3] ...but not before it has held 60 s", a == [], a)
        a = run_seq([{"cpu": 8.0, "cpu_perf": 29.0}] * (slow_n + 10))
        pole("36 [A3] idle down-clocking (8% busy at 29% speed, as on his PC 03:09) is normal: silent", a == [], a)
        a = run_seq([{"cpu": 97.0, "cpu_perf": 171.0}] * (slow_n + 10))
        pole("37 [A3] busy at turbo speed (171%) is healthy: silent", a == [], a)
        a = run_seq([{"passive_limit": float("nan"), "cpu": float("nan"), "cpu_perf": float("inf")}] * (slow_n + 5))
        pole("38b [A3] NaN or infinite counter values never raise and never alarm", a == [], a)
        rd = PdhReader()
        pole("38 [A3] the PDH reader never raises; off Windows it is off and reads nothing",
             (rd.ok is False and rd.read() == {}) if os.name != "nt" else isinstance(rd.read(), dict))
        src_all = Path(__file__).read_text(encoding="utf-8")
        pole("39 [A3] Sentinel loads no kernel driver (no WinRing0, no .sys, no service install)",
             not any(w in src_all for w in ("WinRing0" + "x64.sys", "Create" + "ServiceW", "sc " + "create ")))
        # behaviour, not text: run the real watch loop with a BUSY-only PC, then a DANGER PC
        tmp2 = Path(tempfile.mkdtemp(prefix="sentinel_a2_"))
        keep2 = {k: g[k] for k in ("send_telegram", "machine_label", "sample", "_running_procs", "detect_crashes",
                                   "evaluate", "write_blackbox", "memory_hogs", "HEARTBEAT_EVERY", "BUSY_LOG",
                                   "BASELINE_FILE")}
        keep_sleep2, keep_lad2 = time.sleep, os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = str(tmp2)
        try:
            for kind in ("BUSY", "DANGER"):
                pings, boxes = [], []
                g.update(send_telegram=lambda text: pings.append(text) or True, machine_label=lambda: "pole-pc",
                         sample=lambda: {"t": "00:00:00", "ram": 97.0}, _running_procs=lambda: {},
                         detect_crashes=lambda *a, **k: None,
                         evaluate=(lambda *a, _k=kind, **k: [(_k, "RAM 97% ≥ 92% — held 15s")]),
                         write_blackbox=lambda ring, al: boxes.append(al), memory_hogs=lambda top=5: [],
                         HEARTBEAT_EVERY=0, BUSY_LOG=tmp2 / "busy.log", BASELINE_FILE=tmp2 / "base.json")
                time.sleep = lambda s_: None
                cnt = [0]

                def stop5():
                    cnt[0] += 1
                    return cnt[0] > 5
                watch(dict(DEFAULTS), notify=lambda m: None, stop=stop5, announce=False)
                if kind == "BUSY":
                    busy_ok = (not pings and not boxes and (tmp2 / "busy.log").exists()
                               and len((tmp2 / "busy.log").read_text(encoding="utf-8").splitlines()) == 1)
                else:
                    danger_ok = len(pings) == 1 and len(boxes) == 1
            pole("31 [A2] the live loop: 5 busy passes = 0 pings, 0 black boxes, 1 quiet log line; "
                 "5 danger passes = exactly 1 ping and 1 black box", busy_ok and danger_ok)
        finally:
            g.update(keep2)
            time.sleep = keep_sleep2
            if keep_lad2 is None:
                os.environ.pop("LOCALAPPDATA", None)
            else:
                os.environ["LOCALAPPDATA"] = keep_lad2
            shutil.rmtree(tmp2, ignore_errors=True)
    finally:
        _BREACH_STREAK.clear()
        _BREACH_STREAK.update(keep_streak)
    # ---- [1.9.5] life log, hang guard, watchdog
    keep5, keep_lad5 = dict(_BEAT), os.environ.get("LOCALAPPDATA")
    tmp5 = Path(tempfile.mkdtemp(prefix="sentinel_195_"))
    os.environ["LOCALAPPDATA"] = str(tmp5)
    try:
        lp = life_path()
        pole("41 [1.9.5 I22] the life log sits beside the beat", lp == beat_path().with_name("life.log"), lp)
        fake = "123456789:" + "A" * 35
        life_log("test", error="token %s here" % fake, note="two\nlines")
        txt = lp.read_text(encoding="utf-8")
        pole("42 [1.9.5 I22] a life line: one line, event named, keys hidden",
             txt.count("\n") == 1 and " test " in txt and fake not in txt and "[hidden]" in txt, txt)
        _BEAT.update(state=None, at=0.0)
        beat("watching", force=True); beat("watching", force=True)
        beat("restarting", fault=ValueError("driver reset"), force=True)
        lines = lp.read_text(encoding="utf-8").splitlines()
        pole("43 [1.9.5 I22] every state change and fault is logged once (not every beat)",
             sum(" watching " in l for l in lines) == 1 and any(" restarting " in l and "driver reset" in l for l in lines),
             lines[-3:])
        lp.write_text("x" * (LIFE_CAP + 10), encoding="utf-8"); life_log("after_rotate")
        pole("44 [1.9.5 I22] the life log rotates past its cap",
             lp.with_name("life.log.1").exists() and lp.stat().st_size < 400, lp.stat().st_size)
        # hang guard on a fake clock
        clock = [1000.0]
        def nap(sec): clock[0] += sec
        died = []
        _BEAT.update(state="watching", last_pass_at=1000.0, alive_at=0)
        def nap_pass(sec):                    # passes keep coming
            clock[0] += sec; _BEAT["last_pass_at"] = clock[0]
        r1 = hang_guard(steps=20, clock=lambda: clock[0], nap=nap_pass, die=died.append)
        _BEAT.update(last_pass_at=clock[0])
        r2 = hang_guard(steps=20, clock=lambda: clock[0], nap=nap, die=died.append)
        b = json.loads(beat_path().read_text(encoding="utf-8"))
        hl = [l for l in lp.read_text(encoding="utf-8").splitlines() if " hang " in l]
        pole("45 [1.9.5 HANG GUARD] passes coming = no verdict; no pass for 3 min = hang written with stacks, "
             "beat 'hung', process ends (code 3)",
             r1 == "ok" and r2 == "hung" and died == [3] and b["state"] == "hung" and hl and "stacks=" in hl[-1]
             and "hang_guard" in hl[-1], (r1, r2, died, b.get("state")))
        died.clear(); _BEAT.update(state="watching", last_pass_at=clock[0])
        def nap_sleep(sec):                   # the PC sleeps for an hour in the middle
            clock[0] += sec + (3600 if not died and clock[0] % 7 < 1 else 0)
        jumps = [0]
        def nap_one_sleep(sec):
            clock[0] += sec + (3600 if jumps[0] == 1 else 0); jumps[0] += 1
            _BEAT["last_pass_at"] = clock[0] if jumps[0] not in (2, 3) else _BEAT["last_pass_at"]   # slow to wake
        r3 = hang_guard(steps=4, clock=lambda: clock[0], nap=nap_one_sleep, die=died.append)
        _BEAT.update(state="stopped")
        r4 = hang_guard(steps=20, clock=lambda: clock[0], nap=nap, die=died.append)
        pole("46 [1.9.5 HANG GUARD] a PC that slept an hour is not a hang; a hand-quit Sentinel is never killed",
             r3 == "ok" and r4 == "stopped" and not died, (r3, r4, died))
        _BEAT.update(state="watching", last_pass_at=None, alive_at=clock[0])
        def nap_backoff(sec):                 # the supervisor backing off keeps alive_at fresh
            clock[0] += sec; _BEAT["alive_at"] = clock[0]
        r5 = hang_guard(steps=20, clock=lambda: clock[0], nap=nap_backoff, die=died.append)
        pole("47 [1.9.5 HANG GUARD] the supervisor's back-off counts as alive", r5 == "ok" and not died, r5)
        # watchdog decisions
        now = 10_000.0
        cases = [(None, True), ({"ts": now - 10, "state": "watching"}, False),
                 ({"ts": now - 600, "state": "watching"}, True), ({"ts": now - 99999, "state": "stopped"}, False),
                 ({"ts": now - 5, "state": "hung"}, True), ({"ts": "junk", "state": "watching"}, True), ([], True)]
        got = [watchdog_decision(b_, now)[0] for b_, _ in cases]
        pole("48 [1.9.5 I23] watchdog: start only when dead (no beat, stale, hung, junk); never over a hand-quit "
             "or a fresh beat", got == [w for _, w in cases], got)
        launched = []
        beat_path().write_text(json.dumps({"ts": now - 600, "state": "watching"}), encoding="utf-8")
        go, why = run_watchdog(popen=lambda cmd, **k: launched.append((cmd, k)), now=now)
        pole("49 [1.9.5 I23] watchdog launches THIS file with --tray in the kit folder, and logs why",
             go and launched and launched[0][0][-2:] == [str(Path(__file__).resolve()), "--tray"]
             and launched[0][1].get("cwd") == str(ROOT) and "watchdog_start" in lp.read_text(encoding="utf-8"),
             launched)
        launched.clear()
        beat_path().write_text(json.dumps({"ts": now - 5, "state": "watching"}), encoding="utf-8")
        go2, _ = run_watchdog(popen=lambda cmd, **k: launched.append(cmd), now=now)
        pole("50 [1.9.5 I23] watchdog over a live Sentinel launches nothing", not go2 and not launched)
    finally:
        _BEAT.clear(); _BEAT.update(keep5)
        if keep_lad5 is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = keep_lad5
        shutil.rmtree(tmp5, ignore_errors=True)
    # ---- [1.10] auto update + easy settings, in a temp folder
    global CFG
    keep_cfg, tmp6 = CFG, Path(tempfile.mkdtemp(prefix="sent110_"))
    try:
        CFG = tmp6 / "app" / "data" / "sentinel.json"
        c6 = {"panel_mode": "glass"}
        save_setting(c6, "panel_mode", "glass")
        save_setting(c6, "auto_update", False)
        d6 = json.loads(CFG.read_text(encoding="utf-8"))
        pole("51 [1.10] one-click setting saved and the user's other choices kept",
             d6.get("auto_update") is False and d6.get("panel_mode") == "glass", d6)
        calls = []
        st = auto_update_round(c6, check=lambda **k: calls.append(1) or "staged:9")
        pole("52 [1.10] auto update OFF = no check at all", st == "off" and not calls, (st, calls))
        c6["auto_update"] = True
        lg = tmp6 / "ul.txt"
        st1 = auto_update_round(c6, check=lambda notify, apply: (notify("up to date"), "current")[1], log=lg)
        st2 = auto_update_round(c6, check=lambda notify, apply: (notify("staged v9"), "staged:9")[1], log=lg)
        txt = lg.read_text(encoding="utf-8") if lg.exists() else ""
        pole("53 [1.10] auto update ON: quiet when nothing new, logs a staged update",
             st1 == "current" and st2 == "staged:9" and "up to date" not in txt and "staged v9" in txt, txt)
        def _boom(**k):
            raise RuntimeError("net down")
        pole("54 [1.10] a failing check never crashes Sentinel", auto_update_round(c6, check=_boom, log=lg) == "error")
    finally:
        CFG = keep_cfg
        shutil.rmtree(tmp6, ignore_errors=True)
    # ---- [1.11] Explain my PC parsers (pure, sample data)
    h, ls = explain_updates({"history": [
        {"Title": "Security Intelligence Update for Microsoft Defender Antivirus - KB2267602 (Version 1.465.58.0)", "Date": "/Date(1797065220000)/", "ResultCode": 2},
        {"Title": "2026-12 Cumulative Update for Windows 11 (KB5143899)", "Date": "/Date(1797066240000)/", "ResultCode": 4}],
        "reboot": True, "start": 3, "end": 21})
    pole("55 [1.11] updates card: names the kind + KB, flags a failure, says a restart is waiting, shows active hours",
         "Defender virus definitions" in ls[0] and "KB2267602" in ls[0] and "FAILED" in ls[1] and "monthly Windows update" in ls[1]
         and "waiting for a restart" in h and "3:00 to 21:00" in ls[-1], (h, ls))
    h2, ls2 = explain_startup([{"Name": "NGenuity2Helper", "Command": "x.exe"}, {"Name": "Mystery", "Command": "c:\\m.exe"}])
    pole("56 [1.11] startup card: known programs explained, unknown ones flagged to look up, undo shown",
         "hogged" in ls2[0] and "look it up" in ls2[1] and "Disable" in ls2[-1] and h2.startswith("2 program"), ls2)
    h3, ls3 = explain_crashes([{"Id": 1000, "Message": "Faulting application name: game.exe, version 1"},
                               {"Id": 1000, "Message": "Faulting application name: game.exe, version 1"},
                               {"Id": 41, "Message": "The system has rebooted without cleanly shutting down first."}])
    pole("57 [1.11] crashes card: counts per program, names the worst, counts sudden shutdowns",
         "game.exe: crashed or froze 2" in ls3[0] and "game.exe" in h3 and "1 time" in ls3[-1], (h3, ls3))
    pole("58 [1.11] crashes card: an empty week says so plainly", explain_crashes(None)[0].startswith("No crashes"))
    h4, ls4 = explain_startup([{"Name": "Lkey Sentinel"}, {"Name": "Lkey Sentinel.lnk"}, {"Name": "Docker Desktop"}])
    h6, ls6 = explain_updates({"history": [{"Title": "2026-12 Update (KB5143899) (26300.10253)", "Date": "2026-12-12 04:03", "ResultCode": 1},
                                           {"Title": "9NRZT3Q9R3DL-Microsoft.WindowsAppRuntime.2", "Date": "2026-12-11 20:10", "ResultCode": 2}]})
    pole("61 [1.11] updates card: monthly update and Store app updates named; local time shown as given",
         "monthly Windows update" in ls6[0] and "2026-12-12 04:03" in ls6[0] and "Store app" in ls6[1], ls6)
    keep_cfg2, tmp7 = CFG, Path(tempfile.mkdtemp(prefix="sent112_"))
    try:
        CFG = tmp7 / "app" / "data" / "sentinel.json"
        c7 = {}
        v = apply_choice(c7, LOOKS, "Lite", "looks")
        d7 = json.loads(CFG.read_text(encoding="utf-8"))
        pole("62 [1.12] Looks Lite saves no-animation + dark and remembers the choice",
             d7.get("beacon_animate") is False and d7.get("panel_mode") == "dark" and d7.get("looks") == "Lite", d7)
        apply_choice(c7, SENSITIVITY, "Watchful", "sensitivity")
        d7 = json.loads(CFG.read_text(encoding="utf-8"))
        pole("63 [1.12] Alerts Watchful lowers every threshold and keeps the Looks choice",
             d7.get("gpu_temp_warn") == 78 and d7.get("ram_percent_warn") == 88 and d7.get("looks") == "Lite", d7)
        pole("64 [1.12] an unknown stored choice falls back to the default",
             current_choice({"looks": "Neon??"}, LOOKS, "looks", "Balanced") == "Balanced")
        one = [{"Name": "Lkey Sentinel", "Command": "pythonw x", "Location": "HKU\\S-1\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Run"},
               {"Name": "Docker Desktop", "Command": "d.exe", "Location": "Startup"}]
        pole("65 [1.12] duplicate start-up: none when Sentinel is listed once",
             startup_duplicate(one, "A", "P") is None)
        two = one + [{"Name": "Lkey Sentinel.lnk", "Command": "Lkey Sentinel.lnk", "Location": "Startup"}]
        d65 = startup_duplicate(two, "A", "P")
        pole("66 [1.12] duplicate start-up: the Startup-folder shortcut is the one set aside, with its real path",
             d65 and d65["kind"] == "folder" and d65["path"].endswith("Lkey Sentinel.lnk") and d65["path"].startswith("A"), d65)
        two_lm = [{"Name": "Lkey Sentinel", "Command": "p", "Location": "HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Run"},
                  {"Name": "Lkey Sentinel.lnk", "Command": "x", "Location": "Common Startup"}]
        d66 = startup_duplicate(two_lm, "A", "P")
        pole("66b [1.12] all-users duplicates go through Windows' Yes (admin), file first",
             d66 and d66["kind"] == "admin_file" and d66["path"].startswith("P"), d66)
        pl = plan_one_start(True, {"Lkey Sentinel": "old", "Lkey Sentinel 2": "pythonw lkey_sentinel.py"}, {},
                            ["Lkey Sentinel.lnk", "desktop.ini"], "NEW")
        pole("68 [1.12 ONE START] doubles collapse to one: shortcut moved, extra entry removed, own entry updated",
             pl == [("move_lnk", "Lkey Sentinel.lnk"), ("del_run", "Lkey Sentinel 2"), ("set_run", "Lkey Sentinel", "NEW")], pl)
        pole("69 [1.12 ONE START] already right: nothing to do",
             plan_one_start(True, {"Lkey Sentinel": "NEW", "Steam": "s"}, {}, ["desktop.ini"], "NEW") == [])
        pole("70 [1.12 ONE START] switched off: Sentinel's own entries go, other programs untouched",
             plan_one_start(False, {"Lkey Sentinel": "NEW", "Steam": "s"}, {}, [], "NEW") == [("del_run", "Lkey Sentinel")])
        pole("71 [1.12 ONE START] an all-users entry counts as the one: nothing added on top",
             plan_one_start(True, {}, {"Lkey Sentinel": "x"}, [], "NEW") == [])
        _od = {"OneDrive": '"C:\\Users\\SentinelTest\\AppData\\Local\\Microsoft\\OneDrive\\OneDrive.exe" /background',
               "SentinelOne Agent": "C:\\Program Files\\SentinelOne\\agent.exe", "Lkey Sentinel": "NEW"}
        pole("72b [1.12.2 ONE START] other programs are never touched, even with 'sentinel' in their path or name",
             plan_one_start(True, _od, {"SentinelOne": "x"}, ["SentinelOne Tray.lnk", "OneDrive.lnk"], "NEW") == [], 
             plan_one_start(True, _od, {"SentinelOne": "x"}, ["SentinelOne Tray.lnk", "OneDrive.lnk"], "NEW"))
        pole("72c [1.12.2 ONE START] its own old entries are still found by their command, under any name",
             plan_one_start(True, {"Guard": '"C:\\x\\pythonw.exe" "C:\\K\\lkey_sentinel.py" --tray', "Lkey Sentinel": "NEW"}, {},
                            ["Sentinel.lnk"], "NEW") == [("move_lnk", "Sentinel.lnk"), ("del_run", "Guard")])
        _items = [{"Name": "OneDrive", "Command": "C:\\Users\\SentinelTest\\AppData\\Local\\Microsoft\\OneDrive\\OneDrive.exe", "Location": "HKU\\S-1"},
                  {"Name": "SentinelOne", "Command": "agent.exe", "Location": "HKLM\\Run"},
                  {"Name": "Lkey Sentinel", "Command": "pythonw lkey_sentinel.py --tray", "Location": "HKU\\S-1"}]
        pole("72d [1.12.2] the duplicate check counts only Sentinel's own entries", startup_duplicate(_items, "A", "P") is None,
             startup_duplicate(_items, "A", "P"))
        pole("72 [1.12 ONE START] a test or release copy never touches login",
             _is_installed_copy() is False)
        pole("67 [1.12] every repair explains itself and names a real Windows command",
             all(len(r[1]) > 40 and any(k in r[2] for k in ("Checkpoint-Computer", "sfc /scannow", "DISM")) for r in REPAIRS))
    finally:
        CFG = keep_cfg2
        shutil.rmtree(tmp7, ignore_errors=True)
    pole("59 [1.11] startup card: a program listed twice is named once as a duplicate; count is real",
         any("starts 2 times" in l for l in ls4) and h4.startswith("3 program") and any("containers" in l for l in ls4), ls4)
    h5, ls5 = explain_crashes([{"Id": 1002, "Message": "The program prusa-slicer.exe version 2.8 stopped interacting with Windows"},
                               {"Id": 1000, "Message": "Faulting application name: pythonw.exe, version: 3.10"},
                               {"Id": 1000, "Message": "Faulting application name: pythonw.exe, version: 3.10"}])
    pole("60 [1.11] crashes card: hangs are named; Python is explained as background tools, not 'reinstall'",
         "prusa-slicer.exe" in " ".join(ls5) and "background tools" in h5 and "reinstalling" not in h5, (h5, ls5))
    pole("20 [v470t BEAT] the poles never opened a .env or a private-named file", not opened, opened)
    print("\n%d/%d poles" % (n[0] - len(fails), n[0]))
    print("%d poles, %d failed" % (n[0], len(fails)))
    return not fails


if __name__ == "__main__":
    main()
