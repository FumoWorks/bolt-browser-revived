#!/usr/bin/env python3
"""
Bolt Browser 2.52 Revived Server
--------------------------------
Implements:
  - Bolt native TCP socket protocol (port 1080) with BOLTDATALEN: 64-byte framing
  - Bolt HTTP fallback (/cgi-bin/thdoorkeeper) + HTML5 video .3gp chunk server (port 8080)
  - Bolt TEA request decryption (default handshake key + per-session key)
  - Screen-adaptive Bitstream bitmap fonts (Latin + Cyrillic, 1-bit & 4-bit) via bolt_fonts.py
  - Dual rendering modes:
      * Mobile Mode: screen-adapted layout (<PN,w,h>) with resized JPEG images, links & <video>
      * Desktop Mode: real PC-style render via headless Microsoft Edge tiled into J2ME JPEGs
  - Real-time FFmpeg video-to-3GP chunked transcoder for inline J2ME HTML5 video playback
"""

import argparse
import hashlib
import html
import http.cookiejar
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import zlib

from PIL import Image
import bolt_fonts
import bolt_desktop

# ==============================================================================
# 1. BOLT CRYPTO (TEA) & CHECKSUM
# ==============================================================================

DEFAULT_TEA_KEY = bytes([1, 2, 3, 4, 5, 6, 7, 8, 1, 2, 3, 4, 5, 6, 7, 8])


def session_id_to_tea_key(session_id_int: int) -> bytes:
    """Replicates p.a(boolean): repeats 32-bit LE session_id_int 4 times."""
    le = struct.pack("<I", session_id_int & 0xFFFFFFFF)
    return le * 4


def tea_decrypt(data: bytes, key: bytes) -> bytes:
    """Exact inverse of bh.a(byte[], ..., bl2=true) in Bolt Browser 2.52."""
    k0, k1, k2, k3 = struct.unpack(">4I", key)
    out = bytearray(len(data))
    n = len(data) - (len(data) % 8)
    for i in range(0, n, 8):
        v0, v1 = struct.unpack_from("<2I", data, i)
        s = 0xC6EF3720
        delta = 0x9E3779B9
        for _ in range(32):
            v1 = (v1 - ((((v0 << 4) + k2) & 0xFFFFFFFF) ^ ((v0 + s) & 0xFFFFFFFF) ^ (((v0 >> 5) + k3) & 0xFFFFFFFF))) & 0xFFFFFFFF
            v0 = (v0 - ((((v1 << 4) + k0) & 0xFFFFFFFF) ^ ((v1 + s) & 0xFFFFFFFF) ^ (((v1 >> 5) + k1) & 0xFFFFFFFF))) & 0xFFFFFFFF
            s = (s - delta) & 0xFFFFFFFF
        struct.pack_into("<2I", out, i, v0, v1)
    if len(out) >= 8:
        last = out[-1]
        if last < 8:
            pad_len = last + 1
            if bytes(out[-pad_len:]) == bytes(range(pad_len)):
                return bytes(out[:-pad_len])
    return bytes(out)


def bolt_checksum(data: bytes) -> int:
    """Exact replica of bh.int_a(byte[])."""
    n2 = 0
    n3 = 55665
    for b in data:
        n4 = (b & 0xFF) ^ ((n3 & 0xFFFFFFFF) >> 8)
        n3 = ((n4 + n3) * 52845 + 22719) & 0xFFFFFFFF
        n2 = (n2 + n4) & 0xFFFFFFFF
    return n2 & 0x7FFFFFFF


# ==============================================================================
# 2. BOLT BINARY PROTOCOL ENCODER (VLQ + OPCODES)
# ==============================================================================

def vlq(n: int) -> bytes:
    """Encode unsigned integer in Bolt's 7-bit big-endian VLQ (MSB=1 on last byte)."""
    if n < 0:
        n = 0
    chunks = [n & 0x7F]
    n >>= 7
    while n > 0:
        chunks.append(n & 0x7F)
        n >>= 7
    chunks.reverse()
    chunks[-1] |= 0x80
    return bytes(chunks)


def encode_str(s: str) -> bytes:
    b = s.encode("utf-8", errors="replace")
    return vlq(len(b)) + b


def build_language_pack() -> bytes:
    """Build a complete 344-entry UI language pack (Opcode 77 payload) with zero 'Item X' placeholders."""
    strings = ["" for _ in range(344)]
    known = {
        0: "OK",
        1: "Cancel",
        2: "Yes",
        3: "No",
        4: "Save Page",
        5: "Close",
        6: "Saved Pages",
        7: "Invalid input",
        8: "Exit BOLT?",
        9: "Open",
        10: "Edit",
        11: "Font Size",
        12: "Delete",
        13: "Clear",
        14: "Stop",
        15: "Refresh",
        16: "Home",
        17: "Forward",
        18: "Exit",
        19: "Menu",
        20: "Cancel",
        21: "Copy",
        22: "Paste",
        23: "Split Screen",
        24: "Bookmarks",
        25: "Forward",
        26: "Back",
        27: "Stop",
        28: "Reload",
        29: "Back",
        30: "Home",
        31: "Preferences",
        32: "Clear Data",
        33: "Full Screen",
        34: "Normal View",
        35: "Navigate",
        36: "Options",
        37: "Zoom",
        38: "Help",
        39: "",
        41: "Image Quality",
        42: "Image Quality",
        43: "Landscape",
        44: "Select",
        45: "Edit",
        46: "Delete",
        47: "OK",
        50: "Open",
        51: "Error",
        52: "Connection error. Please try again.",
        53: "Connection failed",
        56: "Loading...",
        57: "BOLT",
        58: "Enter URL",
        59: "Settings",
        60: "Download",
        61: "Properties",
        62: "Cut",
        63: "Copy",
        64: "Find",
        65: "Text",
        66: "Info",
        68: "Connection",
        76: "Security",
        77: "Select All",
        78: "Favorites",
        79: "Low",
        80: "Medium",
        81: "High",
        82: "Off",
        83: "Small",
        84: "Medium",
        85: "Large",
        86: "Go",
        89: "HTTP",
        90: "Socket",
        91: "HTTPS",
        92: "Proxy",
        93: "Clear",
        94: "Open in external player?",
        95: "New version available: ",
        96: " Download?",
        97: "Go",
        98: "Mozilla/5.0 (Mobile; BOLT/2.52)",
        99: "BOLT/2.52 (J2ME)",
        101: "Open",
        104: "RSS Feeds",
        109: "Search",
        110: "BOLT Space",
        111: "Login",
        112: "Logout",
        114: "Clear",
        115: "Password",
        116: "Edit Favorite",
        117: "Add Favorite",
        118: "Username",
        119: "Delete",
        120: "Edit",
        121: "Cookies",
        122: "History",
        123: "Cache",
        124: "Passwords",
        125: "Auto-Complete",
        127: "Privacy",
        128: "Find",
        129: "JavaScript",
        130: "Mobile View",
        131: "Desktop View",
        134: "Download",
        135: "Save",
        136: "Open",
        137: "Yes",
        138: "No",
        139: "Favorites",
        140: "Favorites",
        141: "Loading...",
        142: "Open Folder",
        148: "OK",
        149: "Accept",
        150: "Settings",
        151: "Press OK to start video.",
        153: "Zoom",
        154: "View",
        157: "Select",
        158: "Yes",
        159: "No",
        160: "Details",
        161: "Warning",
        162: "HTTPS error",
        163: "Display",
        164: "Network",
        165: "Advanced",
        166: "Delete ",
        167: "?",
        168: "About",
        171: "Inline Video",
        172: "External Player",
        173: "RTSP Stream",
        174: "Video Quality",
        175: "Overwrite file?",
        183: "Favorites",
        184: "Folders",
        185: "Search...",
        186: "Language",
        187: "Font",
        188: "Theme",
        189: "Message sent",
        190: "Failed to send",
        191: "Share",
        192: " Continue?",
        193: "Reset",
        194: "Download",
        195: "OK",
        196: "Small",
        197: "Medium",
        198: "Large",
        199: "Extra Large",
        200: "Auto",
        201: "Save",
        202: "Saved!",
        203: "Copied",
        204: "Deleted",
        205: "Cleared",
        206: "Buffering",
        209: "New Folder",
        210: "Tab",
        211: "Tabs",
        212: "Enter text",
        213: "Zoom In",
        214: "Zoom Out",
        215: "History",
        216: "Select",
        221: "History",
        222: "Page Info",
        223: "Enter Name",
        224: "Downloads",
        225: "Close Tab",
        227: "Open in Tab",
        236: "Download",
        237: "Downloading...",
        238: "Download complete",
        239: "Memory low",
        240: "New Tab",
        244: "No favorites",
        245: "Sync Favorites",
        246: "Import",
        247: "Export",
        248: "Backup",
        249: "Choose Folder",
        250: "Restore",
        251: "Go",
        252: "Widgets",
        253: "Widgets",
        256: "Sound",
        257: "History",
        258: "Notifications",
        259: "Video Setup: press Cancel to play inline 3GP stream immediately!",
        261: "Connecting...",
        262: "Auto-Connect",
        263: "Disconnected",
        264: "File exists",
        266: "Click to Play Video",
        267: "Playback",
        268: "Streaming",
        269: "Sync",
        270: "On",
        271: "Off",
        272: "Default",
        273: "Custom",
        274: "Enabled",
        275: "Disabled",
        276: "System",
        277: "Save to",
        278: "File saved",
        279: "File error",
        280: "Select File",
        281: "Storage",
        283: "Memory",
        284: "Converting Video",
        285: "Paused",
        286: "Video Playback Error",
        287: "Video Paused",
        288: "Cannot open file",
        289: "Location",
        290: "Next",
        291: "Video Setup",
        293: "Previous",
        294: "Yes",
        295: "No",
        296: "About",
        297: "Storage full",
        298: "Update",
        304: "Widget",
        305: "Back",
        306: "Close",
        307: "Open",
        308: "Menu",
        311: "Click to Play Audio",
        312: "Save Page",
        313: "Saving...",
        314: "Page saved",
        315: "Save failed",
        316: "Playing...",
        317: "Audio requires inline mode",
        318: "Delete file?",
        319: "File access unavailable",
        338: "More",
        339: "URL",
        340: "Full View",
        341: "Split View",
    }
    for k, v in known.items():
        strings[k] = v

    raw = bytearray()
    raw += vlq(len(strings))
    raw += vlq(0)
    for s in strings:
        raw += encode_str(s)
    return zlib.compress(bytes(raw), level=6)


LANG_PACK_ZLIB = build_language_pack()


def encode_font_setup_opcodes(screen_w: int, screen_h: int, use_4bit: bool) -> bytes:
    """Send Opcode 2 (screen-adaptive Latin+Cyrillic FontData8/9/10) + Opcode 90 (at.f())."""
    fonts = bolt_fonts.get_fonts_for_device(screen_w, screen_h, use_4bit=use_4bit)
    out = bytearray()
    for fid, fbytes in fonts:
        out.append(2)
        out += vlq(1)    # u.var_byte_j = 1 (IDs 8, 9, 10)
        out += vlq(0)    # lpk = 0
        out += vlq(fid)  # FontData8 / FontData9 / FontData10
        out += vlq(len(fbytes))
        out += fbytes
    out.append(90)
    return bytes(out)


class BoltPageBuilder:
    """Builds a Bolt binary page stream (opcodes 1, 3, 28, 18, 19, 20, 8, 10, 12, 13, 42, 16)."""

    def __init__(self, url: str, title: str, screen_w: int = 240, screen_h: int = 320, doc_w: int | None = None):
        self.url = url
        self.title = title
        self.screen_w = max(128, screen_w)
        self.screen_h = max(160, screen_h)
        self.doc_w = doc_w if doc_w is not None else self.screen_w
        self.doc_h = self.screen_h
        self.body = bytearray()
        self.palette: list[int] = []
        self.current_color = -1
        self.current_font = -1
        self.next_img_id = 1
        self.links: list[tuple[int, int, int, int, str]] = []  # (x1, y1, x2, y2, href)

    def set_color(self, rgb: int):
        rgb &= 0xFFFFFF
        if rgb == self.current_color:
            return
        self.current_color = rgb
        if rgb in self.palette:
            idx = self.palette.index(rgb)
            self.body.append(18)
            self.body += vlq(idx)
        else:
            idx = len(self.palette)
            self.palette.append(rgb)
            self.body.append(18)
            self.body += vlq(idx)
            self.body += vlq(rgb)

    def set_font(self, font_id: int = 9):
        """font_id: 8=small, 9=medium, 10=large."""
        if font_id == self.current_font:
            return
        self.current_font = font_id
        self.body.append(19)
        self.body += vlq(font_id * 2)
        self.body += vlq(0)

    def fill_rect(self, x: int, y: int, w: int, h: int, rgb: int | None = None):
        if rgb is not None:
            self.set_color(rgb)
        self.body.append(20)
        self.body += vlq(x * 2) + vlq(y * 2) + vlq(w * 2) + vlq(h * 2)

    def draw_text(
        self,
        x: int,
        y: int,
        text: str,
        rgb: int = 0x000000,
        font_id: int = 9,
        style: int = 0,
        is_link: bool = False,
        href: str | None = None,
    ):
        text = text.strip()
        if not text:
            return
        self.set_color(rgb)
        self.set_font(font_id)
        op = 10 if is_link else 8
        self.body.append(op)
        self.body += vlq(x * 2) + vlq(y * 2)
        self.body += vlq(style)  # 0=normal, 1=bold, 4=underline
        self.body += vlq(0)      # flags
        self.body += encode_str(text)
        self.body += vlq(0)      # secondary bytes len
        if is_link and href:
            char_w = 5 if font_id == 8 else (6 if font_id == 9 else 8)
            est_w = min(self.doc_w - x, max(36, len(text) * char_w))
            est_h = 12 if font_id == 8 else (15 if font_id == 9 else 18)
            # Note: y in draw_text is baseline; visual box is [y - est_h, y + 4]
            self.links.append((x, y - est_h, x + est_w, y + 6, href))

    def add_image(self, x: int, y: int, w: int, h: int, img_bytes: bytes, clickable: bool = False):
        """Opcode 12 (Define Image) + Opcode 13 (Draw) or Opcode 15 (Clickable Image)."""
        img_id = self.next_img_id
        self.next_img_id += 1
        self.body.append(12)
        self.body += vlq(0) + vlq(0) + vlq(w) + vlq(h) + vlq(img_id) + vlq(len(img_bytes))
        self.body += img_bytes
        if clickable:
            # Opcode 15: clickable image -> sends exact <mc,x,y> on click!
            self.body.append(15)
            self.body += vlq(img_id) + vlq(x * 2) + vlq(y * 2) + vlq(0) + vlq(0)
        else:
            self.body.append(13)
            self.body += vlq(img_id) + vlq(x * 2) + vlq(y * 2)

    def add_text_input(self, x: int, y: int, w: int, h: int, value: str = "", field_id: int = 0):
        """Opcode 4: Native Bolt plain-text input box (no **** masking, no forced HTTPS!)."""
        self.body.append(4)
        self.body += vlq(x * 2) + vlq(y * 2) + vlq(w * 2) + vlq(h * 2)
        self.body += vlq(field_id)
        self.body += vlq(128)  # max length
        self.body += encode_str(value)
        self.body += vlq(0)    # extra table count = 0

    def add_button(self, x: int, y: int, w: int, h: int, label: str, btn_id: int = 0):
        """Opcode 23: Native Bolt button (sends <mc,cx,cy>)."""
        self.body.append(23)
        self.body += vlq(x * 2) + vlq(y * 2) + vlq(w * 2) + vlq(h * 2)
        self.body += vlq(btn_id)
        self.body += vlq(0)
        self.body += encode_str(label or "Submit")
        self.body += vlq(0)  # extra table count = 0

    def add_video(self, x: int, y: int, w: int, h: int, video_id: str):
        """Opcode 42 (type=0): Inline HTML5 Video Widget!"""
        self.body.append(42)
        self.body += vlq(0)
        self.body += vlq(x * 2) + vlq(y * 2) + vlq(w * 2) + vlq(h * 2)
        self.body += encode_str(video_id)

    def build(self, total_h: int) -> bytes:
        self.doc_h = max(self.screen_h, total_h + 20)
        out = bytearray()
        est_size = max(200, len(self.body) + 128)
        out.append(1)
        out += vlq(0) + vlq(est_size) + vlq(0)
        out.append(3)
        # Never send "https://" to Bolt client in Opcode 3, otherwise Bolt switches
        # its own proxy transport to HTTPS (TLS) against our plain HTTP port!
        # The server itself still fetches real https:// sites transparently.
        client_url = self.url.replace("https://", "http://", 1) if self.url.startswith("https://") else self.url
        out += encode_str(client_url)
        out += encode_str(self.title)
        out += vlq(0)
        out += vlq(0)
        out.append(28)
        out += vlq(0)
        out += vlq(0) + vlq(0)
        out += vlq(self.screen_w * 2) + vlq(self.screen_h * 2)
        out += vlq(self.doc_w * 2) + vlq(self.doc_h * 2)
        out += vlq(0)
        out += self.body
        out.append(16)
        return bytes(out)


# ==============================================================================
# 3. FFMPEG HTML5 VIDEO -> 3GP CHUNKED TRANSCODER
# ==============================================================================

class VideoJob:
    def __init__(self, vid_id: str, source: str, out_dir: str, http_base: str):
        self.vid_id = vid_id
        self.source = source
        self.out_dir = out_dir
        self.http_base = http_base
        self.status = "started"
        self.ready_chunks: list[int] = []
        self.lock = threading.Lock()
        os.makedirs(self.out_dir, exist_ok=True)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            is_demo = self.source.startswith("demo://")
            if is_demo:
                for idx in range(4):
                    out_file = os.path.join(self.out_dir, f"{idx}.3gp")
                    tmp_file = out_file + ".tmp.3gp"
                    freq = 440 + idx * 110
                    cmd = [
                        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-i", "testsrc2=size=176x144:rate=12:duration=5",
                        "-f", "lavfi", "-i", f"sine=frequency={freq}:duration=5",
                        "-c:v", "mpeg4", "-profile:v", "0", "-level", "1", "-pix_fmt", "yuv420p",
                        "-vf", "scale=176:144,setsar=1", "-r", "12", "-b:v", "96k", "-maxrate", "128k", "-bufsize", "256k",
                        "-c:a", "aac", "-ar", "16000", "-ac", "1", "-b:a", "24k",
                        "-f", "3gp", "-movflags", "+faststart",
                        tmp_file,
                    ]
                    subprocess.run(cmd, capture_output=True)
                    if os.path.exists(tmp_file):
                        os.replace(tmp_file, out_file)
                        with self.lock:
                            self.ready_chunks.append(idx)
                        print(f"[VIDEO] {self.vid_id}: chunk {idx}.3gp ready ({os.path.getsize(out_file)} bytes)")
            else:
                stream_src = self.source
                # If source is a web page (e.g. YouTube, Twitch, etc.) rather than direct media, resolve via yt-dlp!
                lower_src = stream_src.lower()
                is_direct = any(ext in lower_src for ext in (".mp4", ".3gp", ".webm", ".mkv", ".avi", ".mov", ".m3u8"))
                if not is_direct and stream_src.startswith("http"):
                    print(f"[VIDEO] Resolving stream via yt-dlp: {stream_src}")
                    try:
                        yd_cmd = [
                            sys.executable, "-m", "yt_dlp",
                            "--remote-components", "ejs:github",
                            "--no-playlist",
                            "-f", "best[height<=240][ext=mp4]/worst[ext=mp4]/best[height<=240]/18/best",
                            "-g",
                            stream_src,
                        ]
                        deno_exe = shutil.which("deno")
                        if not deno_exe:
                            node_exe = shutil.which("node.exe") or shutil.which("node") or "node"
                            yd_cmd.insert(3, f"node:{node_exe}")
                            yd_cmd.insert(3, "--js-runtimes")
                        yd = subprocess.run(
                            yd_cmd,
                            capture_output=True,
                            text=True,
                            timeout=30,
                        )
                        lines = [l.strip() for l in yd.stdout.splitlines() if l.strip().startswith("http")]
                        if lines:
                            stream_src = lines[0]
                            print(f"[VIDEO] yt-dlp resolved direct stream ({len(stream_src)} chars)")
                        else:
                            print(f"[VIDEO] yt-dlp failed: {yd.stderr[:300]}")
                    except Exception as ye:
                        print(f"[VIDEO] yt-dlp error: {ye}")

                for idx in range(40):
                    out_file = os.path.join(self.out_dir, f"{idx}.3gp")
                    tmp_file = out_file + ".tmp.3gp"
                    ss = str(idx * 12)
                    cmd = [
                        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                        "-ss", ss, "-t", "12", "-i", stream_src,
                        "-c:v", "mpeg4", "-profile:v", "0", "-level", "1", "-pix_fmt", "yuv420p",
                        "-vf", "scale=176:144:force_original_aspect_ratio=decrease,pad=176:144:(ow-iw)/2:(oh-ih)/2,setsar=1",
                        "-r", "10", "-b:v", "64k", "-maxrate", "80k", "-bufsize", "160k",
                        "-c:a", "aac", "-ar", "16000", "-ac", "1", "-b:a", "20k",
                        "-f", "3gp", "-movflags", "+faststart",
                        tmp_file,
                    ]
                    res = subprocess.run(cmd, capture_output=True)
                    if res.returncode != 0 or not os.path.exists(tmp_file) or os.path.getsize(tmp_file) < 512:
                        if os.path.exists(tmp_file):
                            os.remove(tmp_file)
                        break
                    os.replace(tmp_file, out_file)
                    with self.lock:
                        self.ready_chunks.append(idx)
                    print(f"[VIDEO] {self.vid_id}: chunk {idx}.3gp ready ({os.path.getsize(out_file)} bytes)")
        except Exception as e:
            print(f"[VIDEO] Error transcoding {self.vid_id}: {e}")
        finally:
            with self.lock:
                self.status = "finished"
            print(f"[VIDEO] {self.vid_id}: finished ({len(self.ready_chunks)} chunks)")

    def status_string(self) -> str:
        with self.lock:
            chunks = ",".join(str(i) for i in self.ready_chunks)
            if chunks:
                chunks += ","
            return f"v|{self.http_base}/video/{self.vid_id}/|{self.status}|{chunks}"


VIDEO_ROOT = os.path.join(tempfile.gettempdir(), "bolt_revived_videos")
VIDEO_JOBS: dict[str, VideoJob] = {}
VIDEO_REGISTRY: dict[str, str] = {
    "demo1": "demo://testsrc",
}


def get_or_start_video(vid_id: str, http_base: str) -> VideoJob:
    if vid_id not in VIDEO_JOBS:
        src = VIDEO_REGISTRY.get(vid_id, vid_id if vid_id.startswith("http") else "demo://testsrc")
        out_dir = os.path.join(VIDEO_ROOT, re.sub(r"[^a-zA-Z0-9_-]", "_", vid_id))
        VIDEO_JOBS[vid_id] = VideoJob(vid_id, src, out_dir, http_base)
    return VIDEO_JOBS[vid_id]


# ==============================================================================
# 4. DUAL-MODE PAGE RENDERERS (MOBILE ADAPTIVE + DESKTOP PC VIA EDGE)
# ==============================================================================

EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]


def find_headless_browser() -> str | None:
    for p in EDGE_PATHS:
        if os.path.isfile(p):
            return p
    return None


def fetch_and_resize_image(url: str, max_w: int, max_h: int = 160, opener=None, referer: str | None = None) -> tuple[int, int, bytes] | None:
    """Download an image (with session cookies & Referer) and transcode to a small J2ME JPEG."""
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Mobile; BOLT/2.52)"}
        if referer:
            headers["Referer"] = referer
        req = urllib.request.Request(url, headers=headers)
        fn = opener.open if opener else urllib.request.urlopen
        with fn(req, timeout=5) as resp:
            raw = resp.read(512 * 1024)
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = im.size
        if w < 4 or h < 4:
            return None
        scale = min(1.0, max_w / w, max_h / h)
        nw = max(8, int(w * scale))
        nh = max(8, int(h * scale))
        im = im.resize((nw, nh), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=72)
        return nw, nh, buf.getvalue()
    except Exception:
        return None


class SmartHTMLCollector(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self.title = ""
        self.in_title = False
        self.in_skip = 0
        self.cur_href: str | None = None
        self.cur_heading = 0
        self.cur_form_idx = -1
        self.forms: list[dict] = []
        self.items: list[tuple] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        d = dict(attrs)
        if tag == "title":
            self.in_title = True
        elif tag in ("script", "style", "noscript", "svg"):
            self.in_skip += 1
        elif self.in_skip == 0:
            if tag == "form":
                action = urllib.parse.urljoin(self.base_url, d.get("action") or self.base_url)
                method = (d.get("method") or "GET").upper()
                self.forms.append({"action": action, "method": method, "hidden": {}, "fields": []})
                self.cur_form_idx = len(self.forms) - 1
            elif tag == "input":
                itype = (d.get("type") or "text").lower()
                name = d.get("name") or ""
                val = d.get("value") or ""
                if itype == "hidden" and self.cur_form_idx >= 0 and name:
                    self.forms[self.cur_form_idx]["hidden"][name] = val
                elif itype in ("text", "search", "password", "email", "number", "tel", "url"):
                    self.items.append(("input", self.cur_form_idx, name, val, d.get("placeholder") or ""))
                elif itype in ("submit", "button"):
                    self.items.append(("submit", self.cur_form_idx, val or "Submit", name))
            elif tag == "button":
                btype = (d.get("type") or "submit").lower()
                if btype == "submit":
                    self.items.append(("submit", self.cur_form_idx, d.get("value") or "OK", d.get("name") or ""))
            elif tag == "a" and "href" in d:
                href = d["href"].strip()
                if href and not href.startswith("javascript:") and not href.startswith("#"):
                    self.cur_href = urllib.parse.urljoin(self.base_url, href)
            elif tag in ("h1", "h2", "h3"):
                self.cur_heading = int(tag[1])
            elif tag == "img" and "src" in d:
                src = d["src"].strip()
                if src and not src.startswith("data:"):
                    self.items.append(("img", urllib.parse.urljoin(self.base_url, src)))
            elif tag == "video":
                src = d.get("src")
                if src:
                    self.items.append(("video", urllib.parse.urljoin(self.base_url, src)))
            elif tag == "source":
                src = d.get("src")
                if src and (".mp4" in src.lower() or ".webm" in src.lower() or ".3gp" in src.lower() or "video" in d.get("type", "").lower()):
                    self.items.append(("video", urllib.parse.urljoin(self.base_url, src)))

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self.in_title = False
        elif tag in ("script", "style", "noscript", "svg"):
            self.in_skip = max(0, self.in_skip - 1)
        elif tag == "form":
            self.cur_form_idx = -1
        elif tag == "a":
            self.cur_href = None
        elif tag in ("h1", "h2", "h3"):
            self.cur_heading = 0

    def handle_data(self, data):
        if self.in_skip > 0:
            return
        text = " ".join(data.split())
        if not text:
            return
        if self.in_title:
            self.title += text
            return
        if self.cur_href:
            self.items.append(("link", text, self.cur_href))
        elif self.cur_heading:
            self.items.append(("heading", text, self.cur_heading))
        else:
            self.items.append(("text", text))


def wrap_text(text: str, max_chars: int) -> list[str]:
    words = text.split()
    lines = []
    cur = ""
    for w in words:
        if len(cur) + len(w) + 1 <= max_chars:
            cur = (cur + " " + w).strip()
        else:
            if cur:
                lines.append(cur)
            while len(w) > max_chars:
                lines.append(w[:max_chars])
                w = w[max_chars:]
            cur = w
    if cur:
        lines.append(cur)
    return lines


def draw_top_nav(p: BoltPageBuilder, title: str, mode: str, doc_w: int):
    """Draw a compact top navigation bar with [Home] and [Mode: Mob/PC] toggle."""
    p.fill_rect(0, 0, doc_w, 26, 0x202124)
    short_title = title[: max(10, (doc_w - 115) // 6)]
    p.draw_text(5, 18, short_title, rgb=0xFFFFFF, font_id=8, style=1)
    mode_label = "[PC]" if mode == "mobile" else "[Mob]"
    p.draw_text(doc_w - 86, 18, mode_label, rgb=0xFABB05, font_id=8, style=1, is_link=True, href="bolt://toggle_mode")
    p.draw_text(doc_w - 42, 18, "[Home]", rgb=0x8AB4F8, font_id=8, style=1, is_link=True, href="http://bolt.revived/home")


def render_home_page(screen_w: int, screen_h: int, mode: str) -> tuple[bytes, list]:
    sizes = bolt_fonts.pick_font_sizes_for_screen(screen_w, screen_h)
    line_s = sizes[0] + 4
    line_m = sizes[1] + 5

    p = BoltPageBuilder("http://bolt.revived/home", "BOLT Revived", screen_w, screen_h)
    p.fill_rect(0, 0, screen_w, 650, 0xF5F7FA)

    # Header banner
    p.fill_rect(0, 0, screen_w, 34, 0x1A73E8)
    p.draw_text(6, 22, "BOLT 2.52 Revived!", rgb=0xFFFFFF, font_id=10, style=1)

    y = 48
    mode_txt = "Mode: Mobile (Adaptive)" if mode == "mobile" else "Mode: PC (Desktop)"
    p.draw_text(6, y, f"{mode_txt} [{screen_w}x{screen_h}]", rgb=0x202124, font_id=8, style=1)
    y += line_s + 2
    toggle_label = "-> Switch to PC Mode" if mode == "mobile" else "-> Switch to Mobile Mode"
    p.draw_text(6, y, toggle_label, rgb=0xD93025, font_id=8, style=4, is_link=True, href="bolt://toggle_mode")
    y += line_m + 4

    p.draw_text(6, y, "Quick Links:", rgb=0x202124, font_id=9, style=1)
    y += line_m
    for label, href in [
        ("-> Example.com", "http://example.com"),
        ("-> FrogFind (Retro Search)", "http://frogfind.com"),
        ("-> 68k.news (Retro News)", "http://68k.news"),
        ("-> Wikipedia (J2ME)", "https://en.m.wikipedia.org/wiki/Java_Platform,_Micro_Edition"),
        ("-> YouTube (Use PC Mode)", "https://www.youtube.com"),
    ]:
        p.draw_text(8, y, label, rgb=0x0B57D0, font_id=9, style=4, is_link=True, href=href)
        y += line_m

    y += 4
    p.draw_text(6, y, "Inline HTML5 Video Demo (3GP):", rgb=0x5F6368, font_id=8)
    y += 8
    vw = min(screen_w - 12, 196)
    vh = 128 if screen_h <= 240 else 144
    p.add_video(6, y, vw, vh, "demo1")
    y += vh + 24

    return p.build(y + 20), p.links


def _pack_desktop_state(
    url: str,
    title: str,
    im: Image.Image,
    inputs: list[dict],
    videos: list[dict],
    screen_w: int,
    screen_h: int,
    sess: "BoltSession",
) -> tuple[bytes, list]:
    """Pack a live Edge CDP screenshot + interactive inputs/videos into Bolt binary opcodes."""
    desk_w, desk_h = im.size
    target_w = max(300, min(480, int(screen_w * 1.75)))
    scale = target_w / desk_w
    target_h = int(desk_h * scale)
    sess.desktop_scale = scale
    sess.desktop_y_offset = 28

    im_scaled = im.resize((target_w, target_h), Image.Resampling.LANCZOS)
    w, h = im_scaled.size
    p = BoltPageBuilder(url, f"PC: {title or url}", screen_w, screen_h, doc_w=w)
    p.fill_rect(0, 0, w, h + 36, 0xFFFFFF)
    draw_top_nav(p, title or url, "desktop", w)

    # Slice into CLICKABLE JPEG tiles (Opcode 15!) so clicking anywhere forwards exact (x, y) to Edge!
    tile_h = 150
    y_off = 28
    for ty in range(0, h, tile_h):
        bh = min(tile_h, h - ty)
        crop = im_scaled.crop((0, ty, w, ty + bh))
        buf = io.BytesIO()
        crop.save(buf, format="JPEG", quality=72)
        p.add_image(0, y_off + ty, w, bh, buf.getvalue(), clickable=True)

    # Overlay native Bolt text inputs (Opcode 5) on top of live Edge <input> boxes!
    sess.form_inputs = []
    for idx, inp in enumerate(inputs[:12]):
        ix = max(0, int(inp["x"] * scale))
        iy = y_off + max(0, int(inp["y"] * scale))
        iw = max(32, min(w - ix, int(inp["w"] * scale)))
        ih = max(18, int(inp["h"] * scale))
        p.add_text_input(ix, iy, iw, ih, value=inp.get("val", ""), field_id=idx + 1)
        sess.form_inputs.append({
            "x1": ix, "y1": iy, "x2": ix + iw, "y2": iy + ih,
            "edge_x": inp["x"] + inp["w"] / 2,
            "edge_y": inp["y"] + inp["h"] / 2,
        })

    # Overlay native Bolt video players (Opcode 42) on top of live Edge <video> tags!
    # IMPORTANT: Bolt hides VideoControl (setVisible(false)) if the widget is wider/taller
    # than the phone screen! Always clamp vw/vh to fit inside screen_w x screen_h.
    for v in videos[:4]:
        vurl = v["src"]
        vid_id = "v_" + hashlib.md5(vurl.encode()).hexdigest()[:10]
        VIDEO_REGISTRY[vid_id] = vurl
        vw = max(120, min(screen_w - 16, int(v["w"] * scale)))
        vh = max(96, min(screen_h - 100, int(v["h"] * scale)))
        vx = max(4, min(w - vw - 4, int(v["x"] * scale)))
        vy = y_off + max(0, int(v["y"] * scale))
        p.add_video(vx, vy, vw, vh, vid_id)

    return p.build(y_off + h + 20), p.links


def render_desktop_edge(url: str, screen_w: int, screen_h: int, sess: "BoltSession") -> tuple[bytes, list] | None:
    """Render real interactive PC version of a website via persistent headless Edge CDP."""
    try:
        print(f"[DESKTOP-CDP] Navigating to {url}...")
        cur_url, title, im, inputs, videos = bolt_desktop.DESKTOP_BROWSER.navigate(url)
        sess.current_url = cur_url or url
        return _pack_desktop_state(cur_url or url, title, im, inputs, videos, screen_w, screen_h, sess)
    except Exception as e:
        print(f"[DESKTOP-CDP] Edge render failed: {e}")
        return None


def render_url(
    url: str,
    screen_w: int,
    screen_h: int,
    mode: str,
    sess: "BoltSession",
    post_data: bytes | None = None,
) -> tuple[bytes, list]:
    if not url or "boltbrowser.com" in url or "bolt.revived" in url:
        sess.form_inputs = []
        sess.form_buttons = []
        sess.forms = []
        return render_home_page(screen_w, screen_h, mode)

    if not url.startswith("http://") and not url.startswith("https://"):
        url = "http://" + url

    # Desktop PC mode via persistent interactive Edge CDP!
    if mode == "desktop" and post_data is None:
        res = render_desktop_edge(url, screen_w, screen_h, sess)
        if res is not None:
            return res
        print("[DESKTOP-CDP] Falling back to Mobile mode")

    # Mobile Adaptive mode (with per-session CookieJar & Referer!)
    print(f"[WEB-MOBILE] {'POST' if post_data else 'GET'} {url} for {screen_w}x{screen_h}")
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Mobile; BOLT/2.52)"}
        if sess.current_url and sess.current_url.startswith("http"):
            headers["Referer"] = sess.current_url
        if post_data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=post_data, headers=headers)
        with sess.opener.open(req, timeout=12) as resp:
            final_url = resp.geturl()
            ctype = (resp.headers.get("Content-Type") or "").lower()
            cdisp = (resp.headers.get("Content-Disposition") or "").lower()
            is_video = (
                ctype.startswith("video/")
                or any(ext in final_url.lower() for ext in (".mp4", ".3gp", ".webm", ".mkv", ".avi", ".mov"))
                or any(ext in cdisp for ext in (".mp4", ".3gp", ".webm", ".mkv"))
            )
            if is_video:
                vid_id = "v_" + hashlib.md5(final_url.encode()).hexdigest()[:10]
                VIDEO_REGISTRY[vid_id] = final_url
                print(f"[VIDEO-LINK] Detected direct video ({ctype}): {final_url} -> id={vid_id}")
                p = BoltPageBuilder(final_url, "BOLT Video Player", screen_w, screen_h)
                p.fill_rect(0, 0, screen_w, screen_h, 0x18191A)
                draw_top_nav(p, "Video Player", mode, screen_w)
                p.draw_text(6, 44, "Video Ready to Play:", rgb=0xFFFFFF, font_id=9, style=1)
                vw = min(screen_w - 12, 200)
                vh = 140 if screen_h <= 240 else 160
                p.add_video(6, 54, vw, vh, vid_id)
                p.draw_text(6, 54 + vh + 20, "<- Back", rgb=0x8AB4F8, font_id=9, style=4, is_link=True, href="bolt://back")
                return p.build(54 + vh + 40), p.links

            raw = resp.read(300 * 1024)
            charset = resp.headers.get_content_charset() or "utf-8"
            html_text = raw.decode(charset, errors="replace")
            url = final_url
    except Exception as e:
        p = BoltPageBuilder(url, "Load Error", screen_w, screen_h)
        p.fill_rect(0, 0, screen_w, screen_h, 0xFFFFFF)
        draw_top_nav(p, "Error", mode, screen_w)
        p.draw_text(6, 48, "Page Load Error:", rgb=0xD93025, font_id=10, style=1)
        for idx, ln in enumerate(wrap_text(str(e), max(18, (screen_w - 12) // 6))[:4]):
            p.draw_text(6, 68 + idx * 14, ln, rgb=0x202124, font_id=8)
        p.draw_text(6, 136, "<- Back to BOLT Home", rgb=0x0B57D0, font_id=9, style=4, is_link=True, href="http://bolt.revived/home")
        return p.build(180), p.links

    collector = SmartHTMLCollector(url)
    collector.feed(html_text)
    title = html.unescape(collector.title.strip()) or url

    sizes = bolt_fonts.pick_font_sizes_for_screen(screen_w, screen_h)
    line_m = sizes[1] + 5
    line_l = sizes[2] + 6
    chars_m = max(16, int((screen_w - 14) / max(5.2, sizes[1] * 0.56)))
    chars_l = max(12, int((screen_w - 14) / max(6.5, sizes[2] * 0.62)))

    p = BoltPageBuilder(url, title, screen_w, screen_h)
    p.fill_rect(0, 0, screen_w, 2600, 0xFFFFFF)
    draw_top_nav(p, title, mode, screen_w)

    sess.forms = collector.forms
    sess.form_inputs = []
    sess.form_buttons = []

    y = 44
    count = 0
    img_count = 0
    for item in collector.items:
        if count > 140 or y > 2350:
            break
        kind = item[0]
        if kind == "video":
            vurl = item[1]
            vid_id = "v_" + hashlib.md5(vurl.encode()).hexdigest()[:10]
            VIDEO_REGISTRY[vid_id] = vurl
            vw = min(screen_w - 12, 196)
            vh = 128 if screen_h <= 240 else 144
            p.add_video(6, y, vw, vh, vid_id)
            y += vh + 20
            count += 1
        elif kind == "img" and img_count < 8:
            res = fetch_and_resize_image(item[1], screen_w - 14, max_h=140, opener=sess.opener, referer=url)
            if res:
                iw, ih, ibytes = res
                p.add_image(6, y, iw, ih, ibytes)
                y += ih + 14
                img_count += 1
                count += 1
        elif kind == "input":
            _, fidx, name, val, placeholder = item
            iw = max(80, screen_w - 16)
            ih = 22
            fid = len(sess.form_inputs) + 1
            p.add_text_input(6, y, iw, ih, value=val, field_id=fid)
            sess.form_inputs.append({
                "x1": 6, "y1": y, "x2": 6 + iw, "y2": y + ih,
                "form_idx": fidx, "name": name, "value": val,
            })
            y += ih + 10
            count += 1
        elif kind == "submit":
            _, fidx, label, name = item
            bw = min(screen_w - 16, max(76, len(label) * 8 + 20))
            bh = 22
            # IMPORTANT: btn_id MUST be 0 (bit 0 = file upload button in g.java!)
            p.add_button(6, y, bw, bh, label, btn_id=0)
            sess.form_buttons.append({
                "x1": 6, "y1": y, "x2": 6 + bw, "y2": y + bh,
                "form_idx": fidx, "name": name, "value": label,
            })
            y += bh + 12
            count += 1
        elif kind == "heading":
            for line in wrap_text(item[1], chars_l):
                p.draw_text(6, y, line, rgb=0x111111, font_id=10, style=1)
                y += line_l
                count += 1
            y += 4
        elif kind == "link":
            text, href = item[1], item[2]
            for line in wrap_text(text, chars_m):
                p.draw_text(6, y, line, rgb=0x0B57D0, font_id=9, style=4, is_link=True, href=href)
                y += line_m
                count += 1
        elif kind == "text":
            for line in wrap_text(item[1], chars_m):
                p.draw_text(6, y, line, rgb=0x222222, font_id=9)
                y += line_m
                count += 1
            y += 4

    return p.build(y + 40), p.links


# ==============================================================================
# 5. SESSION STATE & REQUEST DISPATCHER
# ==============================================================================

class BoltSession:
    def __init__(self, sid_int: int):
        self.sid_int = sid_int
        self.sid_str = f"{sid_int:05d}boltrevived"
        self.tea_key = session_id_to_tea_key(sid_int)
        self.screen_w = 240
        self.screen_h = 320
        self.use_4bit = True
        self.mode = "mobile"  # "mobile" or "desktop"
        self.current_url = "http://bolt.revived/home"
        self.links: list[tuple[int, int, int, int, str]] = []
        self.history: list[str] = []
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))
        self.forms: list[dict] = []
        self.form_inputs: list[dict] = []
        self.form_buttons: list[dict] = []
        self.desktop_scale = 0.5
        self.desktop_y_offset = 28


SESSIONS: dict[int, BoltSession] = {}
DEFAULT_SID = 12345


def get_session(sid_int: int) -> BoltSession:
    if sid_int not in SESSIONS:
        SESSIONS[sid_int] = BoltSession(sid_int)
    return SESSIONS[sid_int]


def handle_bolt_commands(cmd_text: str, is_handshake: bool, sid_int: int, http_base: str) -> bytes:
    """Process Bolt <TAG ...> commands and return binary Bolt response stream."""
    print(f"\n[BOLT CMD] handshake={is_handshake} sid={sid_int}")
    for line in cmd_text.splitlines():
        if line.strip():
            print(f"  >> {line[:120]}")

    sess = get_session(sid_int if sid_int > 0 else DEFAULT_SID)

    # Parse screen dimensions <PN,w,h> and alpha-font capability <DFC 0/1>
    m_pn = re.search(r"<PN,(\d+),(\d+)>", cmd_text)
    if m_pn:
        sess.screen_w = int(m_pn.group(1))
        sess.screen_h = int(m_pn.group(2))
        print(f"  [DEVICE] Screen={sess.screen_w}x{sess.screen_h}")
    if "<DFC 0>" in cmd_text:
        sess.use_4bit = False
    elif "<DFC 1>" in cmd_text:
        sess.use_4bit = True

    resp = bytearray()

    # 1. Always assign session ID on handshake (Opcode 0) + install screen-adapted Latin+Cyrillic fonts!
    if is_handshake:
        sid_bytes = sess.sid_str.encode("utf-8")
        resp.append(0)
        resp += vlq(len(sid_bytes)) + sid_bytes
        resp += vlq(bolt_checksum(sid_bytes))
        if "<FZ," in cmd_text:
            resp += encode_font_setup_opcodes(sess.screen_w, sess.screen_h, use_4bit=sess.use_4bit)

    # 1b. First-run device data probe? <DD 0 0 > -> Opcode 81
    if "<DD 0 " in cmd_text:
        dd_payload = struct.pack(">I", 1) + b"~microedition.platform~"
        resp.append(81)
        resp += vlq(0)
        resp += vlq(len(dd_payload)) + dd_payload
        resp.append(44)
        return bytes(resp)

    # 2. Language pack requested? <LN ...> -> Opcode 77 (always refresh on handshake so menu labels stay up to date!)
    if "<LN 1 " in cmd_text or (is_handshake and "<LN " in cmd_text):
        resp.append(77)
        resp += vlq(1)
        resp += vlq(1)
        resp += vlq(0)
        resp += vlq(len(LANG_PACK_ZLIB)) + LANG_PACK_ZLIB

    # 3. EULA requested on first launch? <EU> -> Opcode 75
    if "<EU>" in cmd_text:
        eula = (
            "BOLT Browser 2.52 Revived!\n\n"
            f"Screen: {sess.screen_w}x{sess.screen_h}\n"
            "Modes: Mobile (Adaptive) + PC (Desktop)\n"
            "HTML5 3GP Video Streaming Ready.\n\n"
            "Press Accept to start!"
        )
        eb = eula.encode("utf-8")
        resp.append(75)
        resp += vlq(len(eb)) + eb
        resp.append(44)
        return bytes(resp)

    # 4. Video chunk status poll? <GV len vid_id> -> Opcode 42 type=2
    m_gv = re.search(r"<GV\s+\d+\s+([^>]+)>", cmd_text)
    if m_gv:
        vid_id = m_gv.group(1).strip()
        job = get_or_start_video(vid_id, http_base)
        status_str = job.status_string()
        print(f"  << [VIDEO STATUS] {status_str}")
        resp.append(42)
        resp += vlq(2)
        resp += vlq(0) + vlq(0) + vlq(0) + vlq(0)
        resp += encode_str(status_str)
        resp.append(44)
        return bytes(resp)

    # 5. URL navigation, search, text input (<tf,>), click (<mc,>), mode toggle, or home page
    target_url = None
    post_data = None
    m_url = re.search(r"<url,([^>]+)>", cmd_text)
    m_se = re.search(r"<SE\s+\d+\s+\d+\s+([^>]+)>", cmd_text)
    m_tf = re.search(r"<tf,([0-9a-fA-F]+),([^>]*)>", cmd_text)
    m_mc = re.search(r"<mc,(-?\d+),(-?\d+)", cmd_text)

    if m_url:
        target_url = m_url.group(1).strip()
    elif m_se:
        query = urllib.parse.quote_plus(m_se.group(1).strip())
        target_url = f"http://frogfind.com/?q={query}"
    elif m_tf and m_mc:
        # User edited an Opcode 5 text field!
        cx, cy = int(m_mc.group(1)), int(m_mc.group(2))
        tf_val = m_tf.group(2)
        print(f"  [INPUT] ({cx}, {cy}) = {tf_val!r}")
        if sess.mode == "desktop" and sess.current_url != "http://bolt.revived/home":
            # Forward text input into live Edge CDP!
            ex = cx / sess.desktop_scale
            ey = max(0, (cy - sess.desktop_y_offset) / sess.desktop_scale)
            for fi in sess.form_inputs:
                if fi["x1"] - 10 <= cx <= fi["x2"] + 10 and fi["y1"] - 10 <= cy <= fi["y2"] + 10:
                    ex, ey = fi["edge_x"], fi["edge_y"]
                    break
            try:
                cur_url, title, im, inputs, videos = bolt_desktop.DESKTOP_BROWSER.fill_input(ex, ey, tf_val)
                page_bytes, links = _pack_desktop_state(cur_url or sess.current_url, title, im, inputs, videos, sess.screen_w, sess.screen_h, sess)
                sess.links = links
                resp += page_bytes
                return bytes(resp)
            except Exception as e:
                print(f"  [DESKTOP-CDP] fill_input error: {e}")
        else:
            # Update mobile form field value in session memory
            for fi in sess.form_inputs:
                if fi["x1"] - 12 <= cx <= fi["x2"] + 12 and fi["y1"] - 12 <= cy <= fi["y2"] + 12:
                    fi["value"] = tf_val
                    print(f"  [FORM] Updated field {fi['name']!r} = {tf_val!r}")
                    break
            resp.append(44)
            return bytes(resp)
    elif m_mc:
        cx, cy = int(m_mc.group(1)), int(m_mc.group(2))
        print(f"  [CLICK] ({cx}, {cy}) mode={sess.mode} links={len(sess.links)} btns={len(sess.form_buttons)}")
        # 1. Check top nav / page links first
        for x1, y1, x2, y2, href in sess.links:
            if x1 - 12 <= cx <= x2 + 12 and y1 - 10 <= cy <= y2 + 10:
                target_url = href
                break
        # 2. Check Mobile form submit buttons
        if not target_url and sess.mode == "mobile":
            for btn in sess.form_buttons:
                if btn["x1"] - 12 <= cx <= btn["x2"] + 12 and btn["y1"] - 12 <= cy <= btn["y2"] + 12:
                    fidx = btn["form_idx"]
                    if 0 <= fidx < len(sess.forms):
                        form = sess.forms[fidx]
                        params = dict(form["hidden"])
                        for fi in sess.form_inputs:
                            if fi["form_idx"] == fidx and fi["name"]:
                                params[fi["name"]] = fi["value"]
                        if btn["name"]:
                            params[btn["name"]] = btn["value"]
                        encoded = urllib.parse.urlencode(params)
                        if form["method"] == "POST":
                            target_url = form["action"]
                            post_data = encoded.encode("utf-8")
                        else:
                            sep = "&" if "?" in form["action"] else "?"
                            target_url = f"{form['action']}{sep}{encoded}" if encoded else form["action"]
                        print(f"  [FORM SUBMIT] {form['method']} {target_url}")
                    break
        # 3. Interactive Desktop CDP click anywhere below top bar!
        if not target_url and sess.mode == "desktop" and cy >= sess.desktop_y_offset and sess.current_url != "http://bolt.revived/home":
            ex = cx / sess.desktop_scale
            ey = (cy - sess.desktop_y_offset) / sess.desktop_scale
            print(f"  [DESKTOP-CDP] Forwarding click ({cx},{cy}) -> Edge ({ex:.1f},{ey:.1f})")
            try:
                cur_url, title, im, inputs, videos = bolt_desktop.DESKTOP_BROWSER.click(ex, ey)
                if cur_url:
                    sess.current_url = cur_url
                page_bytes, links = _pack_desktop_state(cur_url or sess.current_url, title, im, inputs, videos, sess.screen_w, sess.screen_h, sess)
                sess.links = links
                resp += page_bytes
                return bytes(resp)
            except Exception as e:
                print(f"  [DESKTOP-CDP] click error: {e}")
    elif "<GB>" in cmd_text and len(sess.history) >= 2:
        sess.history.pop()
        target_url = sess.history[-1]
    elif "<RF>" in cmd_text:
        target_url = sess.current_url
    elif "<HP>" in cmd_text or "<FID>" in cmd_text or is_handshake:
        target_url = "http://bolt.revived/home"

    if target_url == "bolt://toggle_mode":
        sess.mode = "desktop" if sess.mode == "mobile" else "mobile"
        print(f"  [MODE] Switched to {sess.mode}")
        target_url = sess.current_url
    elif target_url == "bolt://back":
        if len(sess.history) >= 2:
            sess.history.pop()
            target_url = sess.history[-1]
        else:
            target_url = "http://bolt.revived/home"

    if target_url:
        sess.current_url = target_url
        if not sess.history or sess.history[-1] != target_url:
            sess.history.append(target_url)
        page_bytes, links = render_url(target_url, sess.screen_w, sess.screen_h, sess.mode, sess, post_data=post_data)
        sess.links = links
        resp += page_bytes

    if len(resp) == 0:
        resp.append(44)

    return bytes(resp)


# ==============================================================================
# 6. TCP SOCKET SERVER (PORT 1080) & HTTP SERVER (PORT 8080)
# ==============================================================================

def recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("Socket closed")
        buf += chunk
    return bytes(buf)


def recv_line(sock: socket.socket) -> bytes:
    buf = bytearray()
    while True:
        b = sock.recv(1)
        if not b:
            raise EOFError("Socket closed")
        buf += b
        if buf.endswith(b"\r\n"):
            return bytes(buf[:-2])


def handle_socket_client(conn: socket.socket, addr, http_base: str):
    print(f"[SOCK] Connected from {addr}")
    try:
        while True:
            hdr1 = recv_line(conn).decode("ascii", errors="replace")
            hdr2 = recv_line(conn).decode("ascii", errors="replace")
            parts = hdr1.split(",")
            enc_flag = parts[0] if len(parts) > 0 else "00"
            mode = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
            sid_str = parts[2] if len(parts) > 2 else "00000"
            ts_str = parts[3] if len(parts) > 3 else "0"
            length = int(hdr2.split("=", 1)[1].strip()) if "=" in hdr2 else 0

            payload = recv_exact(conn, length) if length > 0 else b""
            sid_int = int(sid_str) if sid_str.isdigit() else 0
            is_handshake = (mode == 8 or sid_int == 0)

            if enc_flag == "03":
                key = DEFAULT_TEA_KEY if is_handshake else get_session(sid_int).tea_key
                payload = tea_decrypt(payload, key)

            cmd_text = payload.decode("utf-8", errors="replace")
            if "<RST>" in cmd_text:
                print("[SOCK] Client sent <RST>")
                continue

            resp_body = handle_bolt_commands(cmd_text, is_handshake, sid_int, http_base)
            ts_num = int(ts_str) if ts_str.isdigit() else 0
            meta = f"BOLTDATALEN:{len(resp_body)},0,{ts_num}"
            header64 = meta.ljust(64, " ").encode("ascii")[:64]
            conn.sendall(header64 + resp_body)
            print(f"[SOCK] Sent {len(resp_body)} bytes (ts={ts_num})")
    except EOFError:
        print(f"[SOCK] Disconnected {addr}")
    except Exception as e:
        print(f"[SOCK] Error from {addr}: {e}")
    finally:
        conn.close()


def start_socket_server(host: str, port: int, http_base: str):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(16)
    print(f"[SOCK] Bolt native socket server listening on {host}:{port}")
    while True:
        conn, addr = srv.accept()
        threading.Thread(target=handle_socket_client, args=(conn, addr, http_base), daemon=True).start()


class BoltHTTPHandler(BaseHTTPRequestHandler):
    http_base = "http://127.0.0.1:8080"

    def log_message(self, fmt, *args):
        msg = fmt % args
        if "Unsupported method ('CONNECT')" in msg or '"CONNECT ' in msg:
            return
        print(f"[HTTP] {self.address_string()} - {msg}")

    def do_GET(self):
        if self.path.startswith("/video/"):
            rel = self.path[len("/video/"):].strip("/")
            parts = rel.split("/")
            if len(parts) == 2:
                vid_id = re.sub(r"[^a-zA-Z0-9_-]", "_", parts[0])
                fname = os.path.basename(parts[1])
                fpath = os.path.join(VIDEO_ROOT, vid_id, fname)
                if os.path.isfile(fpath):
                    data = open(fpath, "rb").read()
                    self.send_response(200)
                    self.send_header("Content-Type", "video/3gpp")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
            self.send_error(404, "Video chunk not found")
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"BOLT Browser 2.52 Revived Server is running!\n")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = self.rfile.read(length) if length > 0 else b""
        xcookie = self.headers.get("x-cookie", "")
        mode = 0
        if "?" in self.path:
            q = self.path.split("?", 1)[1].split("%")[0]
            if q.isdigit():
                mode = int(q)

        sid_int = 0
        encrypted = False
        m_info = re.search(r"BOLTINFO=(\d{2})(\d+)", xcookie)
        if m_info:
            encrypted = (m_info.group(1) == "03")
            sid_int = int(m_info.group(2))

        is_handshake = (mode == 8 or sid_int == 0)
        if encrypted or mode in (3, 8):
            key = DEFAULT_TEA_KEY if is_handshake else get_session(sid_int).tea_key
            payload = tea_decrypt(payload, key)

        cmd_text = payload.decode("utf-8", errors="replace")
        resp_body = handle_bolt_commands(cmd_text, is_handshake, sid_int, self.http_base)

        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        self.wfile.write(resp_body)


def main():
    parser = argparse.ArgumentParser(description="Bolt Browser 2.52 Revived Server")
    parser.add_argument("--host", default=os.environ.get("BIND_HOST", "0.0.0.0"), help="Bind address (default 0.0.0.0)")
    parser.add_argument("--public-host", default=os.environ.get("PUBLIC_HOST", "127.0.0.1"), help="Public host/IP for video URLs")
    parser.add_argument("--socket-port", type=int, default=int(os.environ.get("SOCKET_PORT", "1080")), help="Bolt socket port (default 1080)")
    parser.add_argument("--http-port", type=int, default=int(os.environ.get("HTTP_PORT", "8080")), help="Bolt HTTP & video port (default 8080)")
    args = parser.parse_args()

    http_base = f"http://{args.public_host}:{args.http_port}"
    BoltHTTPHandler.http_base = http_base

    threading.Thread(
        target=start_socket_server,
        args=(args.host, args.socket_port, http_base),
        daemon=True,
    ).start()

    httpd = ThreadingHTTPServer((args.host, args.http_port), BoltHTTPHandler)
    print(f"[HTTP] Bolt HTTP + 3GP Video server listening on {args.host}:{args.http_port} (public: {http_base})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")


if __name__ == "__main__":
    main()
