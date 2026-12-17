#!/usr/bin/env python3
"""SENTINEL SELF-UPDATER v2.0 - pull-based, SIGNED, verify-before-swap.

Why it is built this way: this code updates itself from a public repo, which is
a supply chain. v1 trusted anything that compiled. v2 trusts only what the
release key signed:

  * ONE signed file per release: release_manifest.json, signed in the minisign
    "ED" format (anyone can check it with the official minisign tool too).
  * The manifest names every file with its exact size and SHA-256, so nothing
    can be swapped, mixed or added.
  * Strictly newer than the running version AND than the highest version this
    PC has ever verified (no rollback, no replay).
  * Hard size caps on every download (no endless data).
  * The staged files are checked AGAIN against the signed manifest at start-up,
    before the swap (a file dropped into the folder by something else is refused).
  * Fails closed: no release key installed, no 'cryptography' package, a bad
    signature or a size hit = no update, a plain line, the current version runs.
  * The old version is backed up; nothing is deleted.
  v2.1 (Dec 14 2026, cold audit AUDIT_sentinel_updater_2026-12-14.md):
  * Every message also lands in app/data/update_log.txt (start-up runs under
    pythonw, where print goes nowhere).
  * A failed swap is fully undone (files the release added are removed too)
    and the undo is re-checked; a failed undo is said as FAILED.
  * One update at a time: a thread lock plus a lock file for other processes.
  * The address check parses the URL (no user@host tricks); downloads have a
    total time limit, not just a per-read one.

Usage (unchanged from v1):
    from sentinel_updater import check_for_updates, apply_staged_update
    check_for_updates(notify=print)               # check + stage if newer
    check_for_updates(notify=print, apply=False)  # check only
"""
import base64
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

UPDATER_VERSION = "2.1"

# --- CONFIG: the PUBLIC source this pulls from (read-only, no auth needed) ---
RAW_BASE = "https://raw.githubusercontent.com/Rouxster-Enterprise/Lkey-Sentinel/main"
# A mirror (a test server, or another host if GitHub is down) may be named in SENTINEL_UPDATE_BASE.
# Safe by design: a mirror is never trusted, every byte must still match the release key's signature.
RAW_BASE = os.environ.get("SENTINEL_UPDATE_BASE", "").rstrip("/") or RAW_BASE
MANIFEST_NAME = "release_manifest.json"
SIG_NAME = MANIFEST_NAME + ".minisig"
PRODUCT = "sentinel"

# Only these files may ever be written by an update (no paths, no surprises).
# [1.12.1] sentinel_checkup.py added now (staircase step 1, RELEASE_TRUST.md "Adding a new file"): an older
# updater refuses any manifest naming a file outside ITS list, so the first release that names a new file
# must come AFTER a release that ships an updater allowing it. 1.12.1 ships this updater; 1.13 may then name it.
ALLOWED_FILES = ("lkey_sentinel.py", "sentinel_fixes.py", "sentinel_updater.py", "sentinel_checkup.py")
MANIFEST_CAP = 64 * 1024        # bytes
SIG_CAP = 4 * 1024
FILE_CAP = 2 * 1024 * 1024      # no single Sentinel file is near 2 MB
TOTAL_TIMEOUT = 120             # seconds for one whole download (a slow drip is cut off)
LOG_CAP = 200_000               # bytes, then one rotation
LOCK_STALE = 15 * 60            # a lock file older than this is from a dead process

HERE = Path(__file__).resolve().parent
LOCAL_VERSION_FILE = HERE / "VERSION"
PUBKEY_FILE = HERE / "sentinel_release_key.pub"      # minisign public key file
STATE_FILE = HERE / "app" / "data" / "update_state.json"
STAGE_DIR = HERE / "update_staged"                   # applied on next start
LOG_FILE = HERE / "app" / "data" / "update_log.txt"
LOCK_FILE = HERE / "update.lock"
_THREAD_LOCK = threading.Lock()


def _log(msg):
    """Append one line to the update log. Never raises."""
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > LOG_CAP:
            os.replace(LOG_FILE, LOG_FILE.with_name(LOG_FILE.name + ".1"))
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{stamp} pid={os.getpid()} {str(msg).replace(chr(10), ' | ')}\n")
    except Exception:
        pass


def _logged(notify):
    def _n(msg):
        _log(msg)
        try:
            if notify:
                notify(msg)
        except Exception:
            pass
    return _n


class _UpdateLock:
    """One update job at a time, across threads AND processes. Fails closed:
    if the lock can't be taken, the job is skipped (tried again next time)."""
    def __init__(self):
        self.held = False
        self._thread = False

    def __enter__(self):
        if not _THREAD_LOCK.acquire(blocking=False):
            return self
        self._thread = True
        for _ in range(2):
            try:
                fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write(f"{os.getpid()} {time.time():.0f}\n")
                self.held = True
                return self
            except FileExistsError:
                try:
                    if time.time() - LOCK_FILE.stat().st_mtime > LOCK_STALE:
                        LOCK_FILE.unlink()      # left by a process that died mid-job
                        continue
                except Exception:
                    pass
                break
            except Exception:
                break
        return self

    def __exit__(self, *exc):
        if self.held:
            try:
                LOCK_FILE.unlink()
            except Exception:
                pass
        if self._thread:
            _THREAD_LOCK.release()
        return False


# ---------------------------------------------------------------- helpers
def parse_version(v):
    """'1.2.3' -> (1,2,3). Junk -> (0,)."""
    try:
        nums = re.findall(r"\d+", str(v).strip())
        return tuple(int(n) for n in nums[:3]) or (0,)
    except Exception:
        return (0,)


def _read_local_version():
    try:
        return LOCAL_VERSION_FILE.read_text(encoding="utf-8").strip()
    except Exception:
        return "0.0.0"


def _read_state():
    try:
        st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return st if isinstance(st, dict) else {}   # [PG4] valid JSON but not an object (fuzzing, Dec 8)
    except Exception:
        return {}


def _write_state(state):
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
        return True
    except Exception:
        return False


def _url_ok(url):
    """https to any host, or plain http only to this PC's own test server.
    Parsed, not prefix-matched: 'http://127.0.0.1:80@evil.example/' is refused. [PG1, audit Dec 14]"""
    try:
        u = urllib.parse.urlsplit(url)
        host = (u.hostname or "").lower()
        if not host or u.username is not None or u.password is not None or "@" in u.netloc:
            return False
        if any(c in url for c in "\r\n\t \\"):
            return False
        if u.scheme == "https":
            return True
        return u.scheme == "http" and host in ("127.0.0.1", "localhost")
    except Exception:
        return False


def _fetch_bytes(url, cap, timeout=10, total=None):
    """Fetch at most `cap` bytes within `total` seconds. Returns (bytes, None) or (None, reason)."""
    if not _url_ok(url):
        return None, "update address must be https (or this PC's own test server)"   # [PG1] no file:// etc. (Bandit B310)
    deadline = time.monotonic() + (TOTAL_TIMEOUT if total is None else total)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Sentinel-Updater/" + UPDATER_VERSION})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if not _url_ok(r.geturl()):           # a redirect may not leave https
                return None, "update address must be https (or this PC's own test server)"
            chunks, got = [], 0
            while got <= cap:
                if time.monotonic() > deadline:
                    return None, "download too slow (gave up)"
                want = min(65536, cap + 1 - got)
                part = r.read1(want) if hasattr(r, "read1") else r.read(want)   # read1: returns what has arrived, so the deadline is checked
                if not part:
                    break
                chunks.append(part)
                got += len(part)
            data = b"".join(chunks)
        if len(data) > cap:
            return None, "download bigger than its limit"
        return data, None
    except urllib.error.HTTPError as e:   # the server answered: a missing file is not "offline"
        return None, f"the update server has no {url.rsplit('/', 1)[-1]} (HTTP {e.code})"
    except Exception:
        return None, "offline"


# ------------------------------------------------------- minisign verify
class VerifyError(Exception):
    pass


def load_public_key(text):
    """minisign public key file -> (key_id, Ed25519PublicKey)."""
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except Exception:
        raise VerifyError("the 'cryptography' package is missing, so updates are off")
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    b64 = lines[-1] if lines else ""
    try:
        raw = base64.b64decode(b64, validate=True)
    except Exception:
        raise VerifyError("release key file is damaged")
    if len(raw) != 42 or raw[:2] != b"Ed":
        raise VerifyError("release key file is not an Ed25519 minisign key")
    return raw[2:10], Ed25519PublicKey.from_public_bytes(raw[10:42])


def verify_minisig(data, sig_text, key_id, pubkey):
    """Verify a minisign 'ED' (prehashed) signature. Returns the trusted comment."""
    from cryptography.exceptions import InvalidSignature
    lines = sig_text.replace("\r\n", "\n").split("\n")
    if len(lines) < 4 or not lines[0].startswith("untrusted comment:") \
            or not lines[2].startswith("trusted comment: "):
        raise VerifyError("signature file has the wrong shape")
    try:
        blob = base64.b64decode(lines[1].strip(), validate=True)
        gsig = base64.b64decode(lines[3].strip(), validate=True)
    except Exception:
        raise VerifyError("signature file is damaged")
    if len(blob) != 74 or len(gsig) != 64:
        raise VerifyError("signature file has the wrong length")
    if blob[:2] != b"ED":
        raise VerifyError("only prehashed (ED) signatures are accepted")
    if blob[2:10] != key_id:
        raise VerifyError("signed by a different key")
    sig = blob[10:74]
    trusted = lines[2][len("trusted comment: "):]
    try:
        pubkey.verify(sig, hashlib.blake2b(data, digest_size=64).digest())
        pubkey.verify(gsig, sig + trusted.encode("utf-8"))
    except InvalidSignature:
        raise VerifyError("signature does not match")
    return trusted


def check_manifest(manifest_bytes, sig_text, pub_text, local_version, state):
    """Everything about a release that can be checked before any file is
    fetched. Returns the parsed manifest or raises VerifyError."""
    key_id, pub = load_public_key(pub_text)
    trusted = verify_minisig(manifest_bytes, sig_text, key_id, pub)
    try:
        m = json.loads(manifest_bytes.decode("utf-8"))
    except Exception:
        raise VerifyError("manifest is not valid JSON")
    if not isinstance(m, dict):
        raise VerifyError("manifest is not a list of files")   # [PG4] signed but not an object (fuzzing)
    if not isinstance(state, dict):
        state = {}
    ver = str(m.get("version", ""))
    if m.get("product") != PRODUCT or not re.fullmatch(r"\d+\.\d+\.\d+", ver):
        raise VerifyError("manifest is for another product or has no version")
    fields = dict(kv.split("=", 1) for kv in trusted.split() if "=" in kv)
    if fields.get("product") != PRODUCT or fields.get("version") != ver:
        raise VerifyError("signed comment does not name this release")
    files = m.get("files")
    if not isinstance(files, dict) or not files:
        raise VerifyError("manifest lists no files")
    for name, info in files.items():
        if name not in ALLOWED_FILES:
            raise VerifyError(f"manifest names a file Sentinel never updates: {name!r}")
        if not isinstance(info, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(info.get("sha256", ""))) \
                or not isinstance(info.get("size"), int) or not 0 < info["size"] <= FILE_CAP:
            raise VerifyError(f"manifest entry for {name} is malformed")
    if parse_version(ver) <= parse_version(local_version):
        raise VerifyError("not newer than this PC's version")
    if parse_version(ver) <= parse_version(state.get("highest", "0.0.0")) \
            and state.get("highest_manifest_sha256") != hashlib.sha256(manifest_bytes).hexdigest():
        raise VerifyError("older than a release this PC already verified")
    return m


def _check_file(name, data, m):
    info = m["files"][name]
    if len(data) != info["size"] or hashlib.sha256(data).hexdigest() != info["sha256"]:
        raise VerifyError(f"{name} does not match its signed fingerprint")
    if name.endswith(".py"):
        try:
            compile(data.decode("utf-8"), name, "exec")
        except Exception as e:
            raise VerifyError(f"{name} will not compile: {e}")


# ------------------------------------------------------------- public API
def check_for_updates(notify=print, apply=True):
    """Check the public repo for a newer SIGNED release; stage it if apply."""
    notify = _logged(notify)
    with _UpdateLock() as lk:
        if not lk.held:
            notify("An update check is already running; skipped this one.")
            return "busy"
        return _check_for_updates(notify, apply)


def _check_for_updates(notify, apply):
    local_v = _read_local_version()
    if not PUBKEY_FILE.exists():
        notify("Update check off: the release key isn't installed on this PC yet.")
        return "no_key"
    pub_text = PUBKEY_FILE.read_text(encoding="utf-8")

    mbytes, why = _fetch_bytes(f"{RAW_BASE}/{MANIFEST_NAME}", MANIFEST_CAP)
    sbytes, why2 = (None, why) if mbytes is None else _fetch_bytes(f"{RAW_BASE}/{SIG_NAME}", SIG_CAP)
    if mbytes is None and why and "HTTP 404" in why:
        notify("No signed Sentinel release is published yet; nothing to update.")
        return "no_release"
    if mbytes is None or sbytes is None:
        reason = why or why2
        if reason == "offline":
            notify("Update check skipped (couldn't reach the update server; offline is fine).")
            return "offline"
        notify(f"Update REFUSED for safety: {reason}.")
        return f"rejected:{reason}"

    state = _read_state()
    try:
        m = check_manifest(mbytes, sbytes.decode("utf-8", "replace"), pub_text, local_v, state)
    except VerifyError as e:
        if "not newer" in str(e):
            notify(f"Sentinel is up to date (v{local_v}).")
            return "current"
        notify(f"Update REFUSED for safety: {e}. Keeping v{local_v}.")
        return f"rejected:{e}"

    ver = m["version"]
    notify(f"Signed update available: v{local_v} -> v{ver}")
    if not apply:
        return f"available:{ver}"

    blobs = {}
    for name in m["files"]:
        data, why = _fetch_bytes(f"{RAW_BASE}/{name}", m["files"][name]["size"])
        if data is None:
            if why == "offline":
                notify("Couldn't download the update; will try again next time.")
                return "download_failed"
            if "HTTP" in why:          # the server lacks a listed file: half-published, not tampered
                notify(f"The release on the server is incomplete ({why}); will try again later. Keeping v{local_v}.")
                return f"incomplete:{name}"
            notify(f"Update REFUSED for safety: {name}: {why}. Keeping v{local_v}.")
            return f"rejected:{name} {why}"
        try:
            _check_file(name, data, m)
        except VerifyError as e:
            notify(f"Update REFUSED for safety: {e}. Keeping v{local_v}.")
            return f"rejected:{e}"
        blobs[name] = data

    tmpdir = None
    try:
        for old in HERE.glob("update_staging*"):        # leftovers of a crashed run (v2.0 used .tmp)
            if old.is_dir():
                shutil.rmtree(old, ignore_errors=True)
        tmpdir = Path(tempfile.mkdtemp(prefix="update_staging_", dir=str(HERE)))
        for name, data in blobs.items():
            (tmpdir / name).write_bytes(data)
        (tmpdir / MANIFEST_NAME).write_bytes(mbytes)
        (tmpdir / SIG_NAME).write_bytes(sbytes)
        if STAGE_DIR.exists():
            shutil.rmtree(STAGE_DIR)
        os.replace(tmpdir, STAGE_DIR)
    except Exception as e:
        if tmpdir is not None:
            shutil.rmtree(tmpdir, ignore_errors=True)
        notify(f"Staging failed ({e}); current version untouched.")
        return "stage_failed"

    _raise_floor(ver, mbytes, notify)
    notify(f"Update v{ver} downloaded and its signature verified. It applies the next "
           "time Sentinel starts (this version keeps running until then).")
    return f"staged:{ver}"


def _raise_floor(ver, mbytes, notify=None):
    """Remember the highest verified release (replay floor). Never lowers it."""
    state = _read_state()
    if parse_version(state.get("highest", "0.0.0")) > parse_version(ver):
        return True
    state.update(highest=ver, highest_manifest_sha256=hashlib.sha256(mbytes).hexdigest(),
                 verified_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    if _write_state(state):
        return True
    if notify:
        notify("Note: couldn't save the update memory file (app/data/update_state.json); "
               "the update is still signed and staged, but replay protection is weaker until it can be saved.")
    return False


def _sha(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except Exception:
        return None


def apply_staged_update(notify=print):
    """At START-UP: re-verify the staged release against its signature, back up
    the current files, swap. Returns True if an update was applied."""
    if not STAGE_DIR.exists():
        return False
    notify = _logged(notify)
    with _UpdateLock() as lk:
        if not lk.held:
            notify("Another update job holds the lock; the staged update waits for the next start.")
            return False
        return _apply_staged_update(notify)


def _apply_staged_update(notify):
    if not STAGE_DIR.exists():
        return False

    def _discard(reason):
        notify(f"Staged update refused at start-up ({reason}); discarding it, keeping the current version.")
        try:
            shutil.rmtree(STAGE_DIR)
        except Exception:
            pass
        return False

    try:
        if not PUBKEY_FILE.exists():
            return _discard("no release key")
        mbytes = (STAGE_DIR / MANIFEST_NAME).read_bytes()
        stext = (STAGE_DIR / SIG_NAME).read_text(encoding="utf-8")
        # state may already hold this exact manifest as 'highest'; that is allowed
        m = check_manifest(mbytes, stext, PUBKEY_FILE.read_text(encoding="utf-8"),
                           _read_local_version(), _read_state())
        staged_names = sorted(p.name for p in STAGE_DIR.iterdir()
                              if p.name not in (MANIFEST_NAME, SIG_NAME))
        if staged_names != sorted(m["files"]):
            return _discard("staged files differ from the signed list")
        blobs = {}
        for name in m["files"]:
            data = (STAGE_DIR / name).read_bytes()
            _check_file(name, data, m)
            blobs[name] = data
    except VerifyError as e:
        return _discard(str(e))
    except Exception as e:
        return _discard(f"could not read it: {e}")

    touched = list(blobs) + ["VERSION"]
    existed = {n: _sha(HERE / n) for n in touched if (HERE / n).exists()}
    bak = None
    try:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        bak = HERE / f"update_backup_{stamp}"
        n = 1
        while bak.exists():                       # two applies in one second never share a folder
            bak = HERE / f"update_backup_{stamp}_{n}"; n += 1
        bak.mkdir()
        for name in existed:
            shutil.copy2(HERE / name, bak / name)
            if _sha(bak / name) != existed[name]:
                raise OSError(f"backup of {name} did not copy cleanly")
    except Exception as e:
        notify(f"Couldn't back up the current files ({e}); the staged update waits, nothing was changed.")
        return False

    try:
        for name, data in blobs.items():
            tmp = HERE / (name + ".new")
            tmp.write_bytes(data)
            os.replace(tmp, HERE / name)
        vtmp = HERE / "VERSION.new"
        vtmp.write_text(m["version"], encoding="utf-8")
        os.replace(vtmp, LOCAL_VERSION_FILE)
    except Exception as e:
        bad = []
        for name in touched:
            try:
                tmp = HERE / (name + ".new")
                if tmp.exists():
                    tmp.unlink()
                if name in existed:
                    shutil.copy2(bak / name, HERE / name)
                    if _sha(HERE / name) != existed[name]:
                        bad.append(name)
                elif (HERE / name).exists():       # the release added it: remove so old code stays whole
                    (HERE / name).unlink()
            except Exception:
                bad.append(name)
        if bad:
            notify(f"Couldn't apply the staged update ({e}) and the undo FAILED for: {', '.join(bad)}. "
                   f"Copy them back by hand from {bak.name}.")
        else:
            notify(f"Couldn't apply the staged update ({e}); the old files were put back and checked "
                   f"(backup {bak.name}). It will try again next start.")
        return False

    shutil.rmtree(STAGE_DIR, ignore_errors=True)
    _raise_floor(m["version"], mbytes)
    notify(f"Update v{m['version']} applied (previous files backed up in {bak.name}).")
    return True


if __name__ == "__main__":
    import sys
    if "--apply-staged" in sys.argv:
        print("applied" if apply_staged_update() else "nothing staged")
    elif "--update-now" in sys.argv:
        result = check_for_updates(apply=True)
        if result.startswith("staged:"):
            print("Applying now...")
            print("Applied. Restart Sentinel to run the new version." if apply_staged_update()
                  else "Staged; it will apply on next start.")
        else:
            print(f"Result: {result}")
    elif "--go" in sys.argv:
        print(check_for_updates(apply=True))
    else:
        status = check_for_updates(apply=False)
        print(status)
        if status.startswith("available:"):
            print("\nTo download + apply this signed update, run:\n    python sentinel_updater.py --update-now")
