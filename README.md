# EZ-Scanner

A friendly **police / public-safety radio scanner** for your PC. Listen to live,
public scanner feeds — police, fire, EMS, aviation, weather — and real radio,
**with no hardware required**, from one clean app.

## Quick start

1. Install **Python 3** (https://www.python.org/downloads/, tick *"Add to PATH"*).
2. **Double-click `EZ-Scanner.bat`** (or `EZ_Scanner.pyw`).
3. On launch it **automatically finds live feeds near you and adds them to the
   list** — just select one and press **▶ Play** to listen in the app. The first
   time you play, EZ-Scanner **auto-downloads a portable ffmpeg** (no admin, no
   setup) so it can play and record inside the app.

## Features

- **🔊 In-app playback** of public live audio feeds (auto-installed ffmpeg engine),
  with **Stop** and **volume** — or one-click **Open in browser** for any feed.
- **📍 Auto-add feeds near you** — on launch it detects your approximate location
  (by IP) and automatically pulls **playable** local police/fire/EMS scanner
  streams from the open [radio-browser.info](https://www.radio-browser.info)
  directory, ready to press Play. It also adds Broadcastify / OpenMHz /
  RadioReference links for finding more.
- **🔎 Search feeds** — type a city, agency, or keyword and it adds matching
  playable stations to the list.
- **🔀 Scan** — auto-cycle through your favorite stream channels, like a real
  scanner (12 s per channel).
- **● Record** — save the current stream to an MP3 in `recordings/`.
- **⭐ Favorites** and **➕ add your own stream URL** (paste a direct feed URL).
- **📻 Real radio with no dongle** — WebSDR / KiwiSDR links let you tune actual
  shortwave/ham radio through receivers shared online, right in your browser.

## Why feeds and not "off the air"?

A computer can't receive radio without a **receiver** (e.g. an RTL-SDR dongle or a
real scanner). EZ-Scanner instead plays the **public internet feeds** that people
with receivers broadcast — which is exactly how phone "police scanner" apps work.
If you ever add an RTL-SDR dongle, that opens up true off-air scanning (not part
of this build).

## ⚖ Legal — read this

Receiving public, **unencrypted** feeds is legal in most places, but:

- **Don't** attempt to decode or decrypt **encrypted** transmissions (many police
  agencies now encrypt — those feeds simply won't be available, and that's the law
  working as intended).
- **Don't** use a scanner to assist or commit a crime.
- **Don't** re-broadcast or redistribute feeds against their terms.
- Some regions restrict scanner use (for example, while driving). **Check the laws
  where you live.**

## Command line

```bash
python EZ_Scanner.pyw --list-feeds     # show configured feeds
python EZ_Scanner.pyw --near-me        # detect your area + local feed links
python EZ_Scanner.pyw --setup          # pre-download the ffmpeg audio engine
```

## Files

```
EZ-Scanner.bat     ← double-click to launch
EZ_Scanner.pyw     ← the app (Python/tkinter; no third-party Python packages)
feeds.json         ← editable public-feed list
bin/               ← auto-installed ffmpeg (git-ignored)
recordings/        ← your saved recordings (git-ignored)
settings.json      ← favorites/volume (git-ignored)
```

`bin/`, `recordings/`, and `settings.json` are created at runtime and are **not**
uploaded to GitHub.
