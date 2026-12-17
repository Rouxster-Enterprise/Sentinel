# Lkey Sentinel

**A free guard for your Windows PC. It watches for trouble and tells you before your computer freezes or crashes.**

Made for heavy work and play: **gaming, AI work, video, 3D** and any long job where losing your progress hurts. Sentinel helps keep you safe and keeps your work going.

Sentinel sits quietly by your clock. When your PC gets too hot or runs low on memory, it warns you so you have time to save your work or your game. It never sends your information anywhere unless you turn on Telegram or another add-on yourself.

- **Free.** No account, no ads.
- **Private.** Nothing leaves your PC unless you turn on Telegram or another add-on yourself.
- **Safe.** It watches and warns. It does not close your games or change your settings by itself.

---

## What it does for you

| Sentinel... | What that means for you |
|---|---|
| **Warns you early** | If your PC gets too hot, or your memory (RAM or graphics memory) is almost full, a message pops up so you can save first. During a long game it warns you once, not over and over. |
| **Frees up memory safely** | One click closes extra browser pieces running in the background. It never closes your game, your open tabs or your browser. |
| **Takes a screenshot** | One click saves a picture of your screen to `Pictures\Lkey_Screenshots` and opens the folder for you. |
| **Keeps a "black box"** | Like an airplane's flight recorder, it writes down what your PC was doing just before a problem, so the cause is easier to find. |
| **Helps with some known crashes** | For a few known problems (OneDrive, Copilot) it writes a fix you can read first. **It never runs a fix on its own.** You decide. |
| **Updates itself carefully** | "Check for updates" gets the new version, checks it, keeps a backup of your old one, and only switches over the next time you start it. |
| **Texts your phone (optional)** | If you want, alerts and screenshots can go to your phone through Telegram. Off unless you set it up. |

> **Screenshots show everything on your screen**, including passwords and private messages. Look before you share one. Sentinel puts a short reminder note in the screenshot folder the first time.

---

## How to start (about 5 minutes, one double-click)

1. **Get Sentinel.** On this page, click the green **Code** button, then **Download ZIP**. Right-click the ZIP and choose **Extract All**.
2. **Install.** Open the extracted folder and double-click **`INSTALL.bat`**.
   - If Windows says *"Windows protected your PC"*, click **More info**, then **Run anyway** (it does this for any new file from the internet).
   - Setup shows **one box** listing exactly what it will install: Sentinel, and its own private copy of Python with its helper parts (a 59 MB download from our GitHub, checked by its fingerprint; it lives inside Sentinel's folder and changes nothing else on your PC). Click **Yes** and it does the rest. Click **No** and nothing is installed.
3. **That's it.** Setup starts Sentinel for you and only says **ALL SET** once it is really watching. A Sentinel dot sits by your clock, it starts by itself when you sign in, and safe updates are on.

Sentinel installs into your own user folder (`%LOCALAPPDATA%\Sentinel`). No admin rights are needed, and nothing is installed for other people on the PC. A **Sentinel** icon on the desktop starts it again if you ever quit it.

**The menu** (right-click the Sentinel icon): what's happening now · Check for updates · Screenshot · Open screenshot folder · Free memory (safe) · Quit

---

## Phone alerts (optional)

Make a text file named `.env` in the Sentinel folder (`%LOCALAPPDATA%\Sentinel`: paste that into the File Explorer address bar) with these lines:

```ini
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=your_chat_number
SENTINEL_MACHINE_NAME=GamingPC   # optional: a name so you know which PC sent it
```

With both filled in, warnings and screenshots come to your phone. Without them, everything stays on your PC.
**Keep `.env` private.** Never share it or upload it anywhere.

---

## Changing when it warns you

The first time it runs, Sentinel makes `app\data\sentinel.json`. Change the numbers, then restart Sentinel:

```json
{
  "poll_seconds": 5,
  "gpu_temp_warn": 83,
  "cpu_temp_warn": 90,
  "ram_percent_warn": 92,
  "vram_percent_warn": 94,
  "history_ring": 12
}
```

- `poll_seconds`: how often it checks, in seconds
- `gpu_temp_warn` / `cpu_temp_warn`: the temperature (°C) that triggers a warning
- `ram_percent_warn` / `vram_percent_warn`: how full memory can get (%) before it warns

---

## What it can't do (being honest)

- **It can't stop every crash.** It gives you time to act. It can't fix bad drivers, buggy software or broken hardware.
- **It doesn't control fans or speed.** No overclocking, no fan control.
- **Some PCs hide temperatures.** A few computers need the maker's drivers, or admin rights, before Windows shows the temperature.
- **Linux gets the watcher, not the extras (yet).** See "Works on" below.

---

## Works on

| System | What works | Tested |
|---|---|---|
| **Windows** | Everything: tray icon, warnings, screenshots, free memory, crash helper, updates | Yes, on our own Windows PCs |
| **Linux** | The watcher: it checks your PC, warns in the terminal and keeps the readings log. Start it with `python3 lkey_sentinel.py` (or `--once` for one quick check). The tray icon, screenshots, free memory and the install files are Windows-only for now. | Yes: Linux 6.18, Python 3.13, Dec 9 2026 (one check and a live watch both ran clean) |
| **Mac and others** | Not tested yet | Coming |

We only list a system as working after we've tested it. More are on the way.

---

## Coming next (being tested now)

These are in testing and are **not in this download yet**:

- **Learns your PC's normal**, so it only warns when something is really wrong, with fewer false alarms
- **Restarts itself** if it ever stops or freezes
- **Signed updates**: every update is checked against our signature before it installs, so nobody can slip in a fake one
- **A self-check** you can run any time to make sure Sentinel is healthy

---

## Explain my PC (1.11)

One button in the Panel reads three things that normally take an expert, and says them in plain words. It only reads; it changes nothing.
- Updates: what came in, which failed, whether one waits for a restart, and your active hours.
- Programs that start with Windows: what each one is, which are safe to turn off, duplicates, and how to undo.
- Crashes and freezes in the last 7 days: which programs, how often, and sudden power-offs.

## Settings and repairs (1.12)

Press **Settings & repairs** on the Panel. Every choice is one click, no files to edit:

- **Looks:** Pretty, Balanced or Lite (Lite uses the least power).
- **Updates:** signed automatic updates on or off.
- **Alerts:** Calm, Normal or Watchful.
- **Start Sentinel when I log in:** Sentinel keeps exactly one start-up entry itself, so it never starts twice.
- **Repair tools:** make a restore point, repair Windows files (SFC), repair the Windows image (DISM). Each one explains itself first, Windows asks you Yes, and the work runs in a window you can watch.

## Auto update

From v1.10.2 Sentinel checks for a newer version by itself, about 90 seconds after it starts and then once a day. It only accepts a release signed with the Rouxster Enterprise release key (sentinel_release_key.pub): the signature, every file's fingerprint and size are checked, older versions are refused, and the update is put in place the next time Sentinel starts with the old files kept as a backup. Offline is fine. To turn it off or back on, right-click the Sentinel icon and click "Auto updates" (a tick means on), or press "Auto updates on/off" in the Panel. No files to edit.

## Made by

[Rouxster Enterprise](https://github.com/Rouxster-Enterprise), Sparwood, BC, Canada. Part of the Lkey project.

## License

AGPL-3.0: free to use, read, change and share. If you change Sentinel and share it or run it as a service, you must publish your changes under the same licence. Versions before Dec 12 2026 were MIT. Want to use it on other terms? Ask Rouxster Enterprise. See [LICENSE](LICENSE).
