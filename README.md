# BOLT Browser 2.52 Revived

A clean-room open-source replacement server and JAR patcher for **Bitstream BOLT Browser 2.52 (J2ME)** — the legendary 2011 mobile browser famous for being the only J2ME browser capable of **streaming HTML5 / YouTube video inline directly inside the browser canvas without downloading the whole file**.

Tested and verified working on real J2ME hardware (**Nokia 301 / Series 40** with live YouTube inline 3GP video playback) as well as **KEmulator nnmod** and **MicroEmulator**.

---

## Features

- **Full Protocol Restoration**
  - Dual transport: native **TCP Socket** (`port 1080`, `BOLTDATALEN:` framing) and **HTTP fallback** (`/cgi-bin/thdoorkeeper`, `port 8080`).
  - Complete **32-round TEA** request decryption (default handshake key + per-session key).
  - Binary VLQ rendering stream encoder (`Opcode 0, 1, 2, 3, 4, 8, 10, 12, 13, 15, 16, 18, 19, 20, 23, 28, 42, 44, 75, 77, 81, 90`).
  - Complete **344-string UI Language Pack** restored from client bytecode.
- **Inline HTML5 & YouTube Video Streaming (No Full Download!)**
  - Automatically detects `<video>` elements (including `blob:` streams on YouTube) and direct video links (`.mp4`, `.3gp`, `.webm`, `.mkv`).
  - Resolves streams via **yt-dlp** (`<=240p`) and transcodes on the fly with **FFmpeg** into Nokia-compatible **12-second `.3gp` chunks** (`MPEG-4 Simple Profile 176x144 @ 10fps + AAC-LC 16kHz mono`, ~125 KB/chunk).
  - Streams chunks sequentially into BOLT's native `Opcode 42` widget via J2ME MMAPI (`VideoControl`).
- **Dual Rendering Modes (1-Click `[PC]` / `[Mob]` Toggle)**
  - **Mobile Mode (Adaptive)**: Lightweight, screen-aware layout adapted to `<PN,width,height>`, with resized JPEG images, per-session `CookieJar` + `Referer`, and native HTML forms (`<input>` via `Opcode 4`, `<button>` / `<input type="submit">` via `Opcode 23`).
  - **Desktop PC Mode**: Persistent headless **Chromium / Microsoft Edge** via Chrome DevTools Protocol (CDP), scaled comfortably to `~1.75x` screen width, sliced into clickable JPEG tiles (`Opcode 15`) with real mouse click forwarding, overlaid text inputs (`Opcode 4`), and inline video players (`Opcode 42`).
- **Screen-Adaptive Bitstream Bitmap Fonts (Latin + Cyrillic)**
  - Dynamically generates 3 font sizes (`small / medium / large`) from system TrueType fonts (`Tahoma` / `DejaVuSans`) tailored to each device's resolution and alpha capability (`<DFC 0>` 1-bit or `<DFC 1>` 4-bit antialiased).
- **Clean JVM Constant-Pool JAR/JAD Patcher**
  - Patches `bolt_browser_2.52.jar` to point to any custom IP/domain and ports without length limits, disables legacy TLS proxy errors, and generates a matching `.jad` descriptor.

---

## Repository Structure

```text
.
├── bolt_browser_2.52.jar   # Original unpatched BOLT Browser 2.52 J2ME client
├── bolt_server.py          # Main BOLT proxy, binary renderer & 3GP video server
├── bolt_fonts.py           # Dynamic TTF-to-Bitstream bitmap font generator (Latin + Cyrillic)
├── bolt_desktop.py         # Persistent headless Chromium/Edge CDP controller (PC Mode)
├── patch_jar.py            # JVM constant-pool JAR/JAD patcher
├── patch_for_phone.bat     # Interactive Windows wizard to patch the JAR for your server
├── Dockerfile              # All-in-one Docker image (Python, Chromium, FFmpeg, Deno, yt-dlp)
├── docker-compose.yml      # Production Docker Compose configuration
├── .env.example            # Environment variables template
└── README.md
```

---

## Server Installation

### Option 1: Docker (Recommended for VPS / Linux)

The Docker image bundles **Python 3.11, Chromium, FFmpeg, Deno, Pillow, yt-dlp, and DejaVu fonts** out of the box.

1. **Clone the repository on your server:**
   ```bash
   git clone https://github.com/YOUR_USERNAME/bolt-browser-revived.git
   cd bolt-browser-revived
   ```

2. **Configure your server's public IP or domain:**
   ```bash
   cp .env.example .env
   nano .env
   ```
   Set `PUBLIC_HOST` to your server's public IP address or domain name (this is sent to phones so they can fetch `.3gp` video chunks):
   ```env
   PUBLIC_HOST=203.0.113.10
   SOCKET_PORT=1080
   HTTP_PORT=8080
   ```

3. **Open firewall ports (if using UFW):**
   ```bash
   sudo ufw allow 1080/tcp
   sudo ufw allow 8080/tcp
   ```

4. **Build and start the server:**
   ```bash
   docker compose up -d --build
   ```

5. **Verify it is running:**
   ```bash
   curl http://YOUR_SERVER_IP:8080/
   # Expected: BOLT Browser 2.52 Revived Server is running!
   ```
   View live logs anytime:
   ```bash
   docker compose logs -f --tail=50
   ```

---

### Option 2: Manual Setup (Windows / Linux)

**Requirements:**
- Python 3.10+
- `ffmpeg` in PATH
- `pillow` and `yt-dlp` (`pip install pillow yt-dlp`)
- For YouTube extraction: **Deno** (recommended) or **Node.js ≥ 20**
- For Desktop PC Mode: **Microsoft Edge** or **Chromium / Google Chrome**

**Run the server:**
```bash
python -u bolt_server.py --host 0.0.0.0 --public-host YOUR_SERVER_IP --socket-port 1080 --http-port 8080
```

---

## Patching the JAR for Your J2ME Phone

BOLT Browser 2.52 has its defunct 2011 server (`useng1.boltbrowser.com`) hardcoded inside the `.class` files. Use the included patcher to point it to your server.

### On Windows (Interactive Wizard)
1. Double-click **`patch_for_phone.bat`**.
2. Enter your server IP or domain (e.g. `203.0.113.10` or `bolt.example.com`).
3. Press Enter to accept default ports (`1080` and `8080`) or type custom ones.
4. Copy the generated **`bolt_patched.jar`** and **`bolt_patched.jad`** to your J2ME phone!

### Via Command Line (Windows / Linux / macOS)
```bash
python patch_jar.py \
  --input bolt_browser_2.52.jar \
  --output bolt_custom.jar \
  --host YOUR_SERVER_IP_OR_DOMAIN \
  --socket-port 1080 \
  --http-port 8080
```
This produces both `bolt_custom.jar` and `bolt_custom.jad` (with the exact `MIDlet-Jar-Size`).

---

## Tips for Real Phones & Emulators

- **First Launch**: Accept the EULA dialog on startup. When playing a video for the very first time, BOLT displays a one-time `Video Setup` prompt — press **Cancel** (right softkey) to skip the legacy wizard and immediately start inline 3GP streaming.
- **YouTube**: Switch to **PC Mode** (`[PC]` button in the top bar), navigate to YouTube, and click the inline BOLT video player widget.
- **Real Hardware (e.g., Nokia 301 / Series 40 / S60 / Sony Ericsson)**: Native MMAPI `video/3gpp` playback and antialiased 4-bit bitmap fonts work out of the box.
- **Emulators**:
  - **KEmulator nnmod (x64)**: Full 4-bit font rendering and fast testing. Requires 64-bit VLC installed for `video/3gpp` playback.
  - **MicroEmulator**: Great for testing keypad navigation; note that MicroEmulator's `drawRGB` implementation does not support alpha transparency in bitmap fonts and lacks a built-in 3GP video decoder.

---

## Protocol Overview (Reverse-Engineering Notes)

| Component | Details |
| :--- | :--- |
| **Native Transport** | `socket://<host>:1080` — ASCII header `03,<mode>,<sid5>,<ts15>\r\nLength=<n>\r\n`, 64-byte response header `BOLTDATALEN:<len>,0,<ts>` |
| **HTTP Fallback** | `POST http://<host>:8080/cgi-bin/thdoorkeeper?<mode>%20` |
| **Request Encryption** | 32-round TEA (`delta = 0x9E3779B9`); default handshake key `{1..8, 1..8}`, per-session key derived from first 5 digits of Session ID |
| **Binary Encoding** | 7-bit big-endian VLQ (MSB `0x80` marks final byte), optional streaming ZLIB (`Opcode 11`) |
| **Inline HTML5 Video** | `Opcode 42` (`type=0`) places player widget; client polls `<GV <len> <vid>>`; server replies `Opcode 42` (`type=2`) with `v\|<base_url>\|started\|0,1,2,`; client streams `<base_url><n>.3gp` via HTTP into `Manager.createPlayer(..., "video/3gpp")` |

---

## License

This project is an independent retro-computing & software preservation effort for reviving the discontinued 2011 BOLT Browser client. All server and patcher code is provided under the MIT License.
