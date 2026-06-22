#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EZ-Scanner  —  a friendly police / public-safety radio scanner
==============================================================
Listen to live, public scanner feeds (police, fire, EMS, aviation, weather) and
real radio — no hardware required — from one clean app.

What it does
------------
* Streams public live audio feeds in-app (auto-installs a portable ffmpeg the
  first time, so there's nothing for you to set up).
* "Feeds near me": detects your approximate location from your IP and builds
  one-click links to local feeds on Broadcastify / OpenMHz / RadioReference.
* Scanner automation: auto-cycle ("scan") through your favorites, record a feed
  to a file, volume control, favorites.
* Browser-based real-radio (WebSDR / KiwiSDR) for tuning actual RF with no dongle.

A note on hardware: a PC can't receive radio off the air without a receiver
(e.g. an RTL-SDR dongle). EZ-Scanner instead plays the public internet feeds that
people with receivers broadcast — which is exactly how phone "police scanner"
apps work.

⚖ Legal: receiving public, UNENCRYPTED feeds is legal in most places. Do NOT try
to decode/decrypt encrypted transmissions, use a scanner to assist a crime, or
re-broadcast feeds against their terms. Some regions restrict scanner use (e.g.
while driving). Check your local laws.

Requires only Python 3.7+ with tkinter. ffmpeg is fetched automatically.
"""

import json
import os
import queue
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FEEDS_PATH = os.path.join(BASE_DIR, "feeds.json")
SETTINGS_PATH = os.path.join(BASE_DIR, "settings.json")
BIN_DIR = os.path.join(BASE_DIR, "bin")
REC_DIR = os.path.join(BASE_DIR, "recordings")
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
UA = "EZ-Scanner/1.0"
GEO_URL = "http://ip-api.com/json/?fields=status,country,regionName,city,lat,lon"
# Portable ffmpeg (no installer / no admin). Primary + fallback.
FFMPEG_URLS = [
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-master-latest-win64-gpl.zip",
]
EXE = ".exe" if os.name == "nt" else ""


# --------------------------------------------------------------------------- #
#  Engine (no tkinter)
# --------------------------------------------------------------------------- #
def _which(name):
    return shutil.which(name) or (
        os.path.join(BIN_DIR, name + EXE) if os.path.isfile(os.path.join(BIN_DIR, name + EXE))
        else None)


def ffplay_path():
    return _which("ffplay")


def ffmpeg_path():
    return _which("ffmpeg")


def have_ffmpeg():
    return bool(ffplay_path() and ffmpeg_path())


def download_ffmpeg(progress=None):
    """Fetch a portable ffmpeg build and drop ffplay/ffmpeg/ffprobe into bin/."""
    os.makedirs(BIN_DIR, exist_ok=True)
    ctx = ssl.create_default_context()
    last_err = None
    for url in FFMPEG_URLS:
        try:
            if progress:
                progress(f"Downloading ffmpeg from {urllib.parse.urlsplit(url).netloc}…")
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60, context=ctx) as r, \
                    tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
                shutil.copyfileobj(r, tmp)
                zip_path = tmp.name
            if progress:
                progress("Extracting ffmpeg…")
            wanted = {f"ffplay{EXE}", f"ffmpeg{EXE}", f"ffprobe{EXE}"}
            with zipfile.ZipFile(zip_path) as z:
                for member in z.namelist():
                    base = os.path.basename(member)
                    if base in wanted:
                        with z.open(member) as src, \
                                open(os.path.join(BIN_DIR, base), "wb") as dst:
                            shutil.copyfileobj(src, dst)
            os.unlink(zip_path)
            if have_ffmpeg():
                if progress:
                    progress("ffmpeg ready.")
                return True
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    raise RuntimeError(f"Could not install ffmpeg automatically ({last_err}). "
                       "You can still use 'Open in browser'.")


def geolocate():
    """Approximate location from public IP. Returns dict or None."""
    try:
        req = urllib.request.Request(GEO_URL, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.loads(r.read().decode("utf-8"))
        if d.get("status") == "success":
            return d
    except Exception:  # noqa: BLE001
        pass
    return None


def local_feed_links(city, region):
    """Build one-click links to local scanner feeds for a place."""
    q = urllib.parse.quote_plus(f"{city} {region}".strip())
    place = ", ".join(p for p in (city, region) if p) or "your area"
    return [
        (f"Broadcastify — scanner feeds in {place}",
         "https://www.google.com/search?q=" + urllib.parse.quote_plus(
             f"broadcastify {city} {region} scanner feed"), "web"),
        (f"OpenMHz — systems in {region}",
         "https://www.google.com/search?q=" + urllib.parse.quote_plus(
             f"openmhz {region} scanner"), "web"),
        (f"RadioReference — {place} frequencies",
         "https://www.radioreference.com/db/browse/", "web"),
        (f"Web search — live police scanner {place}",
         "https://www.google.com/search?q=" + q + "+live+police+scanner", "web"),
    ]


# radio-browser.info: a free, open, no-key directory of public internet radio /
# scanner streams with direct, playable stream URLs. Mirrors for resilience.
RB_SERVERS = [
    "https://all.api.radio-browser.info",   # geo round-robin (most reliable)
    "https://de2.api.radio-browser.info",
    "https://de1.api.radio-browser.info",
    "https://nl1.api.radio-browser.info",
]


def _rb_get(path, tries=3):
    """GET a radio-browser endpoint, retrying transient 503s and failing over."""
    ctx = ssl.create_default_context()
    for base in RB_SERVERS:
        for attempt in range(tries):
            try:
                req = urllib.request.Request(base + path, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=15, context=ctx) as r:
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < tries - 1:
                    time.sleep(0.8)
                    continue
                break
            except Exception:  # noqa: BLE001 - DNS/conn issue: try next mirror
                break
    return []


def radio_browser_search(tag=None, name=None, country=None, state=None, limit=20):
    params = {"hidebroken": "true", "order": "clickcount", "reverse": "true",
              "limit": str(limit)}
    if tag:
        params["tag"] = tag
    if name:
        params["name"] = name
    if country:
        params["country"] = country
    if state:
        params["state"] = state
    return _rb_get("/json/stations/search?" + urllib.parse.urlencode(params))


def _stations_to_feeds(stations, seen):
    out = []
    for st in stations:
        url = st.get("url_resolved") or st.get("url")
        if not url or url in seen or st.get("lastcheckok", 1) == 0:
            continue
        seen.add(url)
        loc = ", ".join(x for x in (st.get("state", ""), st.get("country", "")) if x)
        name = (st.get("name") or "(unnamed)").strip().replace("\n", " ")
        out.append({"name": name + (f"  — {loc}" if loc else ""), "url": url,
                    "kind": "stream", "state": st.get("state", "")})
    return out


def fetch_scanner_feeds(country=None, state=None, city=None, limit=40):
    """Auto-discover playable scanner/public-safety streams (near a place).

    radio-browser's country names are inconsistent ('The United States Of
    America'), so we don't filter by country — scanner-tagged stations are
    overwhelmingly US/English — and instead localize via state/city queries and
    rank stations in the user's state to the top.
    """
    seen, out = set(), []
    for tag in ("police", "scanner", "public safety", "police scanner"):
        out += _stations_to_feeds(radio_browser_search(tag=tag, limit=15), seen)
    if state:
        out += _stations_to_feeds(radio_browser_search(name=state, tag="scanner", limit=12), seen)
    if city:
        out += _stations_to_feeds(radio_browser_search(name=city, limit=12), seen)
    if state:  # surface stations actually in the user's state first
        out.sort(key=lambda f: 0 if f.get("state", "").lower() == state.lower() else 1)
    return out[:limit]


def load_feeds():
    try:
        with open(FEEDS_PATH, "r", encoding="utf-8") as f:
            return json.load(f).get("feeds", [])
    except (OSError, ValueError):
        return []


def load_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(s):
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
#  GUI
# --------------------------------------------------------------------------- #
def run_gui(_test=False):
    import tkinter as tk
    from tkinter import messagebox, simpledialog, ttk

    class ScannerGUI(tk.Tk):
        def __init__(self):
            super().__init__()
            self.title("EZ-Scanner  ·  live public-safety radio scanner")
            self.geometry("940x720")
            self.minsize(820, 620)

            self.feeds = load_feeds()
            self.settings = load_settings()
            self.favorites = list(self.settings.get("favorites", []))
            self.volume = int(self.settings.get("volume", 80))
            self.msg_q = queue.Queue()

            self.play_proc = None
            self.rec_proc = None
            self.url_by_item = {}
            self.scanning = False
            self.scan_list = []
            self.scan_idx = 0
            self.scan_after = None
            self.installing = False

            self.status_var = tk.StringVar(value="Ready.")
            self.now_var = tk.StringVar(value="Nothing playing.")
            self.loc_var = tk.StringVar(value="")

            self._build_style()
            self._build_widgets()
            self._refresh_engine_label()
            self._populate()
            self.protocol("WM_DELETE_WINDOW", self._on_close)
            self.after(120, self._drain)
            self.after(800, self.find_near_me)   # auto-add local feeds on launch

        # -------------------------------------------------------- style
        def _build_style(self):
            self.configure(bg="#0f1320")
            st = ttk.Style(self)
            try:
                st.theme_use("clam")
            except tk.TclError:
                pass
            bg, fg, acc = "#0f1320", "#e6e6e6", "#e0245e"
            st.configure(".", background=bg, foreground=fg, fieldbackground="#1a2030")
            st.configure("TFrame", background=bg)
            st.configure("TLabel", background=bg, foreground=fg)
            st.configure("Head.TLabel", font=("Segoe UI Semibold", 11), foreground="#5ad1ff")
            st.configure("Warn.TLabel", background="#3a2e1a", foreground="#ffd479",
                         font=("Segoe UI", 8), padding=6)
            st.configure("Now.TLabel", foreground="#5ad1ff", font=("Segoe UI Semibold", 10))
            st.configure("Dim.TLabel", foreground="#8a90a2", font=("Segoe UI", 8))
            st.configure("TButton", background="#1a2030", foreground=fg, padding=5)
            st.map("TButton", background=[("active", "#2a3450")])
            st.configure("Accent.TButton", background=acc, foreground="white",
                         font=("Segoe UI Semibold", 11), padding=8)
            st.map("Accent.TButton", background=[("active", "#f2497b")])
            st.configure("Treeview", background="#0b0e18", fieldbackground="#0b0e18",
                         foreground="#d7d7d7", rowheight=24, borderwidth=0)
            st.configure("Treeview.Heading", background="#1a2030", foreground=fg)
            st.map("Treeview", background=[("selected", "#7a1538")])
            st.configure("Horizontal.TScale", background=bg)

        # ------------------------------------------------------ widgets
        def _build_widgets(self):
            root = ttk.Frame(self, padding=12)
            root.pack(fill="both", expand=True)
            root.columnconfigure(0, weight=1)
            root.rowconfigure(3, weight=1)

            ttk.Label(root, style="Warn.TLabel", wraplength=900, justify="left",
                      text=("⚖  Listening to public, unencrypted feeds is legal in most areas. "
                            "Don't decode encrypted transmissions, use a scanner to aid a crime, "
                            "or re-broadcast feeds against their terms. Some places restrict "
                            "scanner use (e.g. while driving) — check your local laws.")
                      ).grid(row=0, column=0, sticky="ew", pady=(0, 8))

            top = ttk.Frame(root)
            top.grid(row=1, column=0, sticky="ew")
            top.columnconfigure(3, weight=1)
            ttk.Button(top, text="📍  Find feeds near me", style="Accent.TButton",
                       command=self.find_near_me).grid(row=0, column=0)
            ttk.Button(top, text="🔎 Search feeds", command=self.search_feeds).grid(
                row=0, column=1, padx=6)
            ttk.Label(top, textvariable=self.loc_var, style="Dim.TLabel").grid(
                row=0, column=2, padx=10, sticky="w")
            self.engine_lbl = ttk.Label(top, text="", style="Dim.TLabel")
            self.engine_lbl.grid(row=0, column=3, sticky="e")

            # tree of feeds
            tree_frame = ttk.Frame(root)
            tree_frame.grid(row=3, column=0, sticky="nsew", pady=(8, 6))
            tree_frame.rowconfigure(0, weight=1)
            tree_frame.columnconfigure(0, weight=1)
            self.tree = ttk.Treeview(tree_frame, show="tree", selectmode="browse")
            self.tree.grid(row=0, column=0, sticky="nsew")
            sb = ttk.Scrollbar(tree_frame, command=self.tree.yview)
            sb.grid(row=0, column=1, sticky="ns")
            self.tree.config(yscrollcommand=sb.set)
            self.tree.tag_configure("group", foreground="#5ad1ff")
            self.tree.bind("<Double-1>", lambda e: self.play_selected())

            # now playing
            now = ttk.Frame(root)
            now.grid(row=4, column=0, sticky="ew", pady=(0, 4))
            ttk.Label(now, text="▶", style="Now.TLabel").pack(side="left")
            ttk.Label(now, textvariable=self.now_var, style="Now.TLabel").pack(
                side="left", padx=(6, 0))

            # transport controls
            ctl = ttk.Frame(root)
            ctl.grid(row=5, column=0, sticky="ew")
            ttk.Button(ctl, text="▶ Play / Open", style="Accent.TButton",
                       command=self.play_selected).pack(side="left")
            ttk.Button(ctl, text="■ Stop", command=self.stop_all).pack(side="left", padx=4)
            self.rec_btn = ttk.Button(ctl, text="● Record", command=self.toggle_record)
            self.rec_btn.pack(side="left")
            self.scan_btn = ttk.Button(ctl, text="🔀 Scan favorites", command=self.toggle_scan)
            self.scan_btn.pack(side="left", padx=4)
            ttk.Label(ctl, text="Vol").pack(side="left", padx=(12, 2))
            self.vol = ttk.Scale(ctl, from_=0, to=100, value=self.volume,
                                 command=self._on_vol, length=120)
            self.vol.pack(side="left")

            # favorites controls
            fav = ttk.Frame(root)
            fav.grid(row=6, column=0, sticky="ew", pady=(6, 0))
            ttk.Button(fav, text="⭐ Add to favorites", command=self.add_favorite).pack(side="left")
            ttk.Button(fav, text="➕ Add your own stream…", command=self.add_custom).pack(
                side="left", padx=4)
            ttk.Button(fav, text="🗑 Remove favorite", command=self.remove_favorite).pack(side="left")
            ttk.Button(fav, text="📂 Recordings", command=self.open_recordings).pack(side="left", padx=4)
            ttk.Button(fav, text="↻ Reload feeds", command=self.reload_feeds).pack(side="left")

            ttk.Label(self, textvariable=self.status_var, anchor="w",
                      background="#e0245e", foreground="white", padding=(8, 3)).pack(
                fill="x", side="bottom")

        # ------------------------------------------------------ helpers
        def _refresh_engine_label(self):
            if have_ffmpeg():
                self.engine_lbl.config(text="Audio engine: ffmpeg ✓ (in-app play + record)",
                                       foreground="#7ee787")
            else:
                self.engine_lbl.config(
                    text="Audio engine: not installed — click a stream to set up, or plays in browser",
                    foreground="#ffce6b")

        def _populate(self):
            self.tree.delete(*self.tree.get_children())
            self.url_by_item.clear()
            groups = {}

            def group(name):
                if name not in groups:
                    groups[name] = self.tree.insert("", "end", text=name, open=True,
                                                    tags=("group",))
                return groups[name]

            if self.favorites:
                g = group("⭐ Favorites")
                for fav in self.favorites:
                    it = self.tree.insert(g, "end", text="   " + fav["name"])
                    self.url_by_item[it] = (fav["url"], fav.get("kind", "stream"))
            for feed in self.feeds:
                g = group(feed.get("category", "Feeds"))
                it = self.tree.insert(g, "end", text="   " + feed["name"])
                self.url_by_item[it] = (feed["url"], feed.get("kind", "stream"))

        def _selected(self):
            sel = self.tree.selection()
            if sel and sel[0] in self.url_by_item:
                return self.tree.item(sel[0], "text").strip(), *self.url_by_item[sel[0]]
            return None

        def _on_vol(self, _=None):
            self.volume = int(float(self.vol.get()))

        def _set_status(self, t):
            self.status_var.set(t)

        # -------------------------------------------------- near me / search
        def _remove_group(self, title):
            for child in self.tree.get_children():
                if self.tree.item(child, "text") == title:
                    for c in self.tree.get_children(child):
                        self.url_by_item.pop(c, None)
                    self.tree.delete(child)

        def _insert_feed_group(self, title, feeds, index="end"):
            self._remove_group(title)
            g = self.tree.insert("", index, text=title, open=True, tags=("group",))
            for f in feeds:
                it = self.tree.insert(g, "end", text="   " + f["name"])
                self.url_by_item[it] = (f["url"], f.get("kind", "stream"))
            return g

        def find_near_me(self):
            self._set_status("Detecting your location and finding live feeds…")
            threading.Thread(target=self._geo_worker, daemon=True).start()

        def _geo_worker(self):
            loc = geolocate()
            if loc:
                feeds = fetch_scanner_feeds(state=loc.get("regionName"), city=loc.get("city"))
            else:
                feeds = fetch_scanner_feeds()
            self.msg_q.put(("geo", loc, feeds))

        def _apply_geo(self, loc, feeds):
            city = loc.get("city", "") if loc else ""
            region = loc.get("regionName", "") if loc else ""
            if loc:
                self.loc_var.set(f"📍 {city}, {region}")
            links = [{"name": n, "url": u, "kind": k}
                     for n, u, k in local_feed_links(city, region)]
            self._insert_feed_group("Find more (open in browser)", links, index=0)
            if feeds:
                self._insert_feed_group("📍 Near you — live feeds (press Play)", feeds, index=0)
                self.tree.see(self.tree.get_children()[0])
                self._set_status(f"Auto-added {len(feeds)} live feeds — pick one and press Play.")
            else:
                self._set_status("Couldn't reach the feed directory (check internet). "
                                 "You can still use the browser links and test streams.")

        def search_feeds(self):
            kw = simpledialog.askstring(
                "Search feeds",
                "City, agency, or keyword  (e.g. 'Dallas police', 'fire', 'aviation'):",
                parent=self)
            if not kw:
                return
            self._set_status(f"Searching live feeds for '{kw}'…")
            threading.Thread(target=self._search_worker, args=(kw,), daemon=True).start()

        def _search_worker(self, kw):
            seen = set()
            feeds = _stations_to_feeds(radio_browser_search(name=kw, limit=40), seen)
            if len(feeds) < 5:
                feeds += _stations_to_feeds(radio_browser_search(tag=kw, limit=20), seen)
            self.msg_q.put(("search", kw, feeds))

        def _apply_search(self, kw, feeds):
            if not feeds:
                self._set_status(f"No playable feeds found for '{kw}'. Try a broader term.")
                return
            self._insert_feed_group(f"🔎 Results: {kw}", feeds, index=0)
            self.tree.see(self.tree.get_children()[0])
            self._set_status(f"Found {len(feeds)} feeds for '{kw}' — pick one and press Play.")

        # -------------------------------------------------- playback
        def play_selected(self):
            sel = self._selected()
            if not sel:
                self._set_status("Pick a feed first.")
                return
            name, url, kind = sel
            if kind in ("web", "rf"):
                webbrowser.open(url, new=2)
                self._set_status(f"Opened in browser: {name}")
                return
            self._play_stream(name, url)

        def _play_stream(self, name, url):
            if not have_ffmpeg():
                if messagebox.askyesno(
                        "Set up audio engine",
                        "In-app playback needs a small one-time download of ffmpeg "
                        "(portable, no admin). Download it now?\n\n"
                        "(Or choose No to just open the stream in your browser.)"):
                    self.install_ffmpeg(then_play=(name, url))
                else:
                    webbrowser.open(url, new=2)
                    self._set_status(f"Opened in browser: {name}")
                return
            self._stop_play()
            try:
                self.play_proc = subprocess.Popen(
                    [ffplay_path(), "-nodisp", "-loglevel", "quiet",
                     "-volume", str(self.volume), url],
                    creationflags=CREATE_NO_WINDOW)
                self.now_var.set(name)
                self._set_status(f"Playing: {name}")
            except Exception as exc:  # noqa: BLE001
                self._set_status(f"Playback failed: {exc}")

        def _stop_play(self):
            if self.play_proc:
                try:
                    self.play_proc.terminate()
                except Exception:  # noqa: BLE001
                    pass
                self.play_proc = None

        def stop_all(self):
            self._stop_scan()
            self._stop_play()
            self._stop_record()
            self.now_var.set("Nothing playing.")
            self._set_status("Stopped.")

        # -------------------------------------------------- ffmpeg setup
        def install_ffmpeg(self, then_play=None):
            if self.installing:
                return
            self.installing = True
            self._set_status("Setting up audio engine (downloading ffmpeg)…")
            threading.Thread(target=self._install_worker, args=(then_play,),
                             daemon=True).start()

        def _install_worker(self, then_play):
            try:
                download_ffmpeg(progress=lambda m: self.msg_q.put(("status", m)))
                self.msg_q.put(("installed", then_play))
            except Exception as exc:  # noqa: BLE001
                self.msg_q.put(("install_err", str(exc)))

        # -------------------------------------------------- recording
        def toggle_record(self):
            if self.rec_proc:
                self._stop_record()
                return
            sel = self._selected()
            if not sel or sel[2] in ("web", "rf"):
                self._set_status("Select a playable stream to record.")
                return
            if not have_ffmpeg():
                self._set_status("Recording needs ffmpeg — click a stream to set it up first.")
                return
            name, url, _ = sel
            os.makedirs(REC_DIR, exist_ok=True)
            safe = "".join(c if c.isalnum() else "_" for c in name)[:40]
            out = os.path.join(REC_DIR, f"{safe}_{time.strftime('%Y%m%d_%H%M%S')}.mp3")
            try:
                self.rec_proc = subprocess.Popen(
                    [ffmpeg_path(), "-y", "-i", url, "-c:a", "libmp3lame", "-b:a", "128k", out],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
                self.rec_btn.config(text="● Recording…")
                self._set_status(f"Recording to {out}")
            except Exception as exc:  # noqa: BLE001
                self._set_status(f"Record failed: {exc}")

        def _stop_record(self):
            if self.rec_proc:
                try:
                    self.rec_proc.terminate()
                except Exception:  # noqa: BLE001
                    pass
                self.rec_proc = None
                self.rec_btn.config(text="● Record")
                self._set_status("Recording saved.")

        def open_recordings(self):
            os.makedirs(REC_DIR, exist_ok=True)
            try:
                if os.name == "nt":
                    os.startfile(REC_DIR)  # noqa: S606
                else:
                    subprocess.Popen(["xdg-open", REC_DIR])
            except OSError as exc:
                self._set_status(str(exc))

        # -------------------------------------------------- scan mode
        def toggle_scan(self):
            if self.scanning:
                self._stop_scan()
                return
            self.scan_list = [(f["name"], f["url"]) for f in self.favorites
                              if f.get("kind", "stream") == "stream"]
            if not self.scan_list:
                self._set_status("Add some stream favorites first, then Scan.")
                return
            if not have_ffmpeg():
                self._set_status("Scanning needs ffmpeg — click a stream to set it up first.")
                return
            self.scanning = True
            self.scan_idx = 0
            self.scan_btn.config(text="⏹ Stop scan")
            self._scan_tick()

        def _scan_tick(self):
            if not self.scanning:
                return
            name, url = self.scan_list[self.scan_idx % len(self.scan_list)]
            self._play_stream(f"[scan] {name}", url)
            self.scan_idx += 1
            self.scan_after = self.after(12000, self._scan_tick)  # 12s dwell per channel

        def _stop_scan(self):
            self.scanning = False
            if self.scan_after:
                self.after_cancel(self.scan_after)
                self.scan_after = None
            self.scan_btn.config(text="🔀 Scan favorites")

        # -------------------------------------------------- favorites
        def add_favorite(self):
            sel = self._selected()
            if not sel:
                self._set_status("Select a feed to favorite.")
                return
            name, url, kind = sel
            if any(f["url"] == url for f in self.favorites):
                self._set_status("Already in favorites.")
                return
            self.favorites.append({"name": name, "url": url, "kind": kind})
            self._populate()
            self._set_status(f"Added to favorites: {name}")

        def add_custom(self):
            url = simpledialog.askstring("Add stream",
                                         "Paste a direct audio stream URL (or any feed URL):",
                                         parent=self)
            if not url:
                return
            name = simpledialog.askstring("Add stream", "Name it:", parent=self) or url
            kind = "stream" if url.lower().startswith("http") and any(
                url.lower().endswith(x) for x in (".mp3", ".aac", ".m3u8", "mp3", "aac")) else "stream"
            self.favorites.append({"name": name, "url": url, "kind": kind})
            self._populate()
            self._set_status(f"Added: {name}")

        def remove_favorite(self):
            sel = self._selected()
            if not sel:
                return
            _, url, _ = sel
            before = len(self.favorites)
            self.favorites = [f for f in self.favorites if f["url"] != url]
            if len(self.favorites) != before:
                self._populate()
                self._set_status("Removed from favorites.")

        def reload_feeds(self):
            self.feeds = load_feeds()
            self._populate()
            self._refresh_engine_label()
            self._set_status(f"Reloaded {len(self.feeds)} feeds.")

        # -------------------------------------------------- drain
        def _drain(self):
            try:
                while True:
                    msg = self.msg_q.get_nowait()
                    if msg[0] == "geo":
                        self._apply_geo(msg[1], msg[2])
                    elif msg[0] == "search":
                        self._apply_search(msg[1], msg[2])
                    elif msg[0] == "status":
                        self._set_status(msg[1])
                    elif msg[0] == "installed":
                        self.installing = False
                        self._refresh_engine_label()
                        self._set_status("Audio engine ready.")
                        if msg[1]:
                            self._play_stream(*msg[1])
                    elif msg[0] == "install_err":
                        self.installing = False
                        self._set_status(msg[1])
                        messagebox.showwarning("ffmpeg", msg[1])
            except Exception:
                pass
            self.after(150, self._drain)

        # -------------------------------------------------- settings
        def _on_close(self):
            self.stop_all()
            self.settings.update({"favorites": self.favorites, "volume": self.volume})
            save_settings(self.settings)
            self.destroy()

    app = ScannerGUI()
    if _test:
        return app
    app.mainloop()


# --------------------------------------------------------------------------- #
#  Minimal CLI
# --------------------------------------------------------------------------- #
def run_cli(argv):
    import argparse
    p = argparse.ArgumentParser(prog="EZ_Scanner",
                                description="Friendly public-safety radio scanner. "
                                            "Run with no arguments for the GUI.")
    p.add_argument("--list-feeds", action="store_true", help="list configured feeds")
    p.add_argument("--near-me", action="store_true", help="show your area + local feed links")
    p.add_argument("--setup", action="store_true", help="download the ffmpeg audio engine")
    args = p.parse_args(argv)
    if args.list_feeds:
        for f in load_feeds():
            print(f"  [{f.get('kind','stream'):6}] {f['name']}\n            {f['url']}")
        return 0
    if args.near_me:
        loc = geolocate()
        if not loc:
            print("Could not detect location.")
            return 1
        print(f"Approx location: {loc.get('city')}, {loc.get('regionName')}, {loc.get('country')}")
        for name, url, _ in local_feed_links(loc.get("city", ""), loc.get("regionName", "")):
            print(f"  {name}\n    {url}")
        return 0
    if args.setup:
        try:
            download_ffmpeg(progress=print)
            print("ffmpeg installed to", BIN_DIR)
            return 0
        except Exception as exc:  # noqa: BLE001
            print(exc, file=sys.stderr)
            return 2
    p.print_help()
    return 0


def main():
    if len(sys.argv) > 1:
        sys.exit(run_cli(sys.argv[1:]))
    run_gui()


if __name__ == "__main__":
    main()
