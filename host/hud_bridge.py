"""Shared host PC bridge for BLE and the optional v0.5 display link."""
import argparse
import asyncio
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import serial
from serial.tools import list_ports
from bleak import BleakClient, BleakScanner

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(HERE, "hud-token.txt")
WIFI_CREDS_FILE = os.path.join(HERE, "wifi-creds.json")
WRITE_UUID = "ac410001-7a01-4b0a-9a9f-8c2a013a0001"
STATUS_UUID = "ac410002-7a01-4b0a-9a9f-8c2a013a0001"
HTTP_PORT = 8765
TCP_PORT = 8766        # HUD -> server TCP link (newline-delimited UTF-8)
DISCOVERY_PORT = 8767  # UDP discovery broadcast/response


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


HUB_FILE = Path(os.environ.get("SGH_HUB_TOKEN_FILE", "~/voice-hub/token.txt")).expanduser()


def hub_access(headers):
    try:
        expected = HUB_FILE.read_bytes().strip()
    except FileNotFoundError:
        return not os.path.lexists(HUB_FILE) and "SGH_HUB_TOKEN_FILE" not in os.environ
    except OSError:
        return False
    values = headers.get_all("X-Hub-Token", [])
    return bool(expected) and len(values) == 1 and hmac.compare_digest(
        expected, values[0].encode("utf-8"))


def save_private(path, value):
    f = tempfile.NamedTemporaryFile(mode="w", dir=HERE, delete=False)
    try:
        with f:
            f.write(value)
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def serial_status(port, scan):
    if port:
        ports = [port]
    elif scan:
        ports = [p.device for p in list_ports.comports()]
    else:
        return None
    for device in ports:
        try:
            s = serial.Serial(device, 115200, timeout=0.4)
        except Exception:
            continue
        try:
            # Keep DTR/RTS deasserted: on this board an RTS/DTR edge reboots
            # it (which regenerates the pairing code). Settle after opening
            # in case the open itself rebooted it, then read the live code.
            s.setDTR(False)
            s.setRTS(False)
            time.sleep(1.2)
            s.reset_input_buffer()
            s.write(b"STATUS\n")
            buf = b""
            end = time.time() + 2.0
            while time.time() < end and b" id=SG-HUD\n" not in buf:
                data = s.read(256)
                if data:
                    buf += data.replace(b"\r", b"")
            m = re.search(
                rb"(?m)^STATUS v([\d.]+) paired=(\d) connected=(\d) authorized=(\d) "
                rb"mirror=(\d) rot=(\d) code=([0-9]{6}) wifi=[01] ip=\S+ id=SG-HUD\n",
                buf,
            )
            if m:
                return {
                    "port": device,
                    "version": m.group(1).decode(),
                    "paired": m.group(2) == b"1",
                    "code": m.group(7).decode(),
                }
        except Exception:
            pass
        finally:
            try:
                s.setDTR(False)
                s.setRTS(False)
            except Exception:
                pass
            try:
                s.close()
            except Exception:
                pass
    return None


def char_units(ch):
    # HUD message area is 128px wide (units here are pixels): fullwidth
    # glyph advance = 16px, ASCII advance = 12px (5x7 font drawn at 2x).
    return 12 if ord(ch) < 0x80 else 16


def wrap_lines(text, capacity=128):
    lines = []
    for seg in text.split("\n"):
        cur, w = "", 0
        for ch in seg:
            u = char_units(ch)
            if w + u > capacity and cur:
                lines.append(cur)
                cur, w = "", 0
            cur += ch
            w += u
        lines.append(cur)
    return lines


def paginate(text, lines_per_page=4):
    lines = wrap_lines(text)
    pages = []
    for i in range(0, len(lines), lines_per_page):
        page = "\n".join(lines[i:i + lines_per_page])
        # Firmware stores at most 200 bytes of TXT payload.
        while len(("TXT:" + page).encode("utf-8")) > 200 and "\n" in page:
            page = page.rsplit("\n", 1)[0]
        pages.append(page)
    return pages


def sanitize(text):
    out = "".join(
        ch if (ch == "\n" or ord(ch) >= 32) else " " for ch in text
    )
    out = re.sub(r"[ \t]+", " ", out)
    out = "\n".join(line.strip() for line in out.split("\n"))
    return out.strip()


class DiscoveryProtocol(asyncio.DatagramProtocol):
    """UDP discovery: HUD broadcasts SGHUD_DISCOVER, we unicast back
    SGHUD_SERVER <tcp_port> so it knows where to connect."""

    def __init__(self, hud):
        self.hud = hud
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if data.strip() == b"SGHUD_DISCOVER":
            self.transport.sendto(
                f"SGHUD_SERVER {TCP_PORT}".encode(), addr
            )


class Hud:
    def __init__(self, options):
        self.options = options
        self.connected = False
        self.authorized = False
        self.last_notify = ""
        self.error = ""
        self.queue = None  # asyncio.Queue, created in loop thread
        self.client = None
        self._waiters = []  # (prefix, asyncio.Future)
        self.token = ""
        if options.save_creds and os.path.exists(TOKEN_FILE):
            value = Path(TOKEN_FILE).read_text().strip()
            if re.fullmatch("[0-9a-f]{32}", value):
                self.token = value
        # Wi-Fi transport state (v0.5)
        self.wifi_writer = None      # asyncio StreamWriter of the HUD
        self.wifi_connected = False  # both proofs verified
        self.tcp_server = None
        self.udp_transport = None

    # -- notify handling -------------------------------------------------
    def on_notify(self, _sender, data):
        msg = data.decode("utf-8", errors="replace")
        if msg == "PAIR_RESET":
            if self.queue is not None:
                while not self.queue.empty():
                    self.queue.get_nowait()
                    self.queue.task_done()
            self.authorized = False
            self.token = ""
            if self.wifi_writer:
                self.wifi_writer.close()
                self.wifi_connected = False
            if self.options.save_creds:
                try:
                    Path(TOKEN_FILE).unlink(missing_ok=True)
                except OSError:
                    log("credential cleanup failed")
        self.last_notify = msg if msg in {
            "AUTH_OK", "TXT_OK", "PONG", "WIFI_OK", "PAIR_RESET"
        } else "notification"
        for expected, fut in list(self._waiters):
            if fut.done():
                continue
            if expected == "TOKEN:" and re.fullmatch(r"TOKEN:[0-9a-f]{32}", msg):
                fut.set_result(msg[6:])
            elif msg == expected and expected != "TOKEN:":
                fut.set_result(msg)

    async def request(self, message, expected, timeout=6):
        fut = asyncio.get_running_loop().create_future()
        self._waiters.append((expected, fut))
        try:
            await self.write_ble(message)
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self._waiters.remove((expected, fut))

    async def write_ble(self, text):
        await self.client.write_gatt_char(
            WRITE_UUID, text.encode(), response=True
        )

    async def display(self, text):
        if self.wifi_connected and self.wifi_writer is not None:
            page = text.replace("\r", " ").replace("\n", " ")
            self.wifi_writer.write(("TXT:" + page + "\n").encode())
            await self.wifi_writer.drain()
        elif self.connected and self.authorized:
            await self.write_ble("TXT:" + text)
        else:
            log("drop (not ready)")

    async def auth_flow(self, st):
        if (not self.options.address or
                self.client.address.lower() != self.options.address.lower()):
            return
        if (self.options.port or self.options.scan) and not st:
            self.error = "SG-HUD serial identity unavailable"
            return
        if st and not st["paired"]:
            self.token = ""
            if self.wifi_writer:
                self.wifi_writer.close()
                self.wifi_connected = False
            value = await self.request("PAIR:" + st["code"], "TOKEN:")
            if value:
                self.token = value
                self.authorized = True
                if self.options.save_creds:
                    save_private(TOKEN_FILE, value)
        elif self.token:
            self.authorized = bool(await self.request("AUTH:" + self.token, "AUTH_OK"))
        if not self.authorized:
            self.error = "BLE authorization unavailable"
            log("BLE authorization unavailable")

    async def sender(self):
        while True:
            text, hold = await self.queue.get()
            try:
                await self.display(text)
            except Exception:
                log("send failed")
            self.queue.task_done()
            if hold:
                await asyncio.sleep(hold)

    async def run(self):
        self.queue = asyncio.Queue()
        asyncio.create_task(self.sender())
        if self.options.wifi:
            await self.start_wifi_servers()
        if not self.options.address:
            log("BLE disabled (set SGH_BLE_ADDRESS)")
            await asyncio.Future()
        while True:
            try:
                # Probe serial BEFORE connecting: opening the port can reset
                # the board, and the STATUS reply carries the fresh code.
                st = await asyncio.get_running_loop().run_in_executor(
                    None, serial_status, self.options.port, self.options.scan
                )
                dev = await BleakScanner.find_device_by_address(
                    self.options.address, timeout=15.0
                )
                if dev is None or dev.address.lower() != self.options.address.lower():
                    log("selected HUD not found, retry")
                    await asyncio.sleep(3)
                    continue
                async with BleakClient(
                    dev, winrt={"use_cached_services": False}
                ) as client:
                    self.client = client
                    self.connected = True
                    self.error = ""
                    log("BLE connected")
                    await client.start_notify(
                        STATUS_UUID, lambda sender, data, peer=client:
                        self.on_notify(sender, data) if self.client is peer else None
                    )
                    await self.auth_flow(st)
                    while client.is_connected:
                        await asyncio.sleep(1.0)
                    log("BLE disconnected")
            except Exception:
                log("connection failed")
            self.client = None
            self.connected = False
            self.authorized = False
            await asyncio.sleep(3)

    # -- called from HTTP thread ------------------------------------------
    def enqueue(self, lines, hold=1.4):
        if self.queue is None:
            return 0
        n = 0
        for i, line in enumerate(lines):
            h = hold if i < len(lines) - 1 else 0
            self.queue.put_nowait((line, h))
            n += 1
        return n

    async def ping(self):
        if self.connected and self.authorized:
            return await self.request("PING", "PONG", 4)

    # -- Wi-Fi transport (v0.5) -------------------------------------------
    async def start_wifi_servers(self):
        loop = asyncio.get_running_loop()
        try:
            self.udp_transport, _ = await loop.create_datagram_endpoint(
                lambda: DiscoveryProtocol(self),
                local_addr=(self.options.bind, DISCOVERY_PORT),
            )
            self.tcp_server = await asyncio.start_server(
                self.handle_wifi_client, self.options.bind, TCP_PORT, limit=160
            )
            log(
                f"wifi: discovery UDP :{DISCOVERY_PORT}, "
                f"TCP server :{TCP_PORT}"
            )
        except OSError:
            if self.udp_transport:
                self.udp_transport.close()
            log("Wi-Fi listener startup failed")

    async def handle_wifi_client(self, reader, writer):
        try:
            key = self.token.encode()
            if not re.fullmatch(rb"[0-9a-f]{32}", key):
                return
            hello = await asyncio.wait_for(reader.readline(), 10)
            match = re.fullmatch(rb"NONCE:([0-9a-f]{32})\r?\n", hello)
            if not match:
                return
            nonce = match[1]
            challenge = secrets.token_hex(16).encode()
            proof = hmac.digest(key, nonce, "sha256").hex().encode()
            writer.write(b"PROOF:" + proof + b":" + challenge + b"\n")
            await writer.drain()
            reply = await asyncio.wait_for(reader.readline(), 10)
            expected = hmac.digest(key, b"HUD:" + nonce + challenge, "sha256").hex().encode()
            if key != self.token.encode() or not hmac.compare_digest(
                    reply, b"HUD:" + expected + b"\r\n"):
                return
            if self.wifi_writer:
                self.wifi_writer.close()
            self.wifi_writer = writer
            self.wifi_connected = True
            log("Wi-Fi display connected")
            await reader.read(1)  # No inbound application messages.
        except (OSError, ValueError, asyncio.TimeoutError):
            log("Wi-Fi session failed")
        finally:
            if self.wifi_writer is writer:
                self.wifi_writer = None
                self.wifi_connected = False
            writer.close()

    async def wifi_provision(self, ssid, password):
        """Push Wi-Fi credentials to the HUD over BLE (one-time setup).
        Returns (sent, confirmed): sent means the WIFISET write went out,
        confirmed means the HUD replied WIFI_OK."""
        if not (self.connected and self.authorized and self.client):
            return (False, False)
        got = await self.request(f"WIFISET:{ssid}\t{password}", "WIFI_OK")
        return (True, bool(got))


HUD = None
LOOP = None


def run_ble_thread():
    global LOOP
    LOOP = asyncio.new_event_loop()
    asyncio.set_event_loop(LOOP)
    LOOP.run_until_complete(HUD.run())


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not hub_access(self.headers):
            return self._json(403, {"error": "forbidden"})
        if self.path == "/status":
            self._json(
                200,
                {
                    "connected": HUD.connected,
                    "authorized": HUD.authorized,
                    "wifi_connected": HUD.wifi_connected,
                    "last_notify": HUD.last_notify,
                    "has_token": bool(HUD.token),
                    "error": HUD.error,
                    "queued": HUD.queue.qsize() if HUD.queue else 0,
                },
            )
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if not hub_access(self.headers):
            return self._json(403, {"error": "forbidden"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= 65536:
                raise ValueError
            raw = self.rfile.read(length) if length else b"{}"
            args = json.loads(raw.decode() or "{}")
            if not isinstance(args, dict):
                raise ValueError
        except Exception:
            return self._json(400, {"error": "invalid request"})
        if self.path in ("/say", "/text"):
            text = sanitize(str(args.get("text", "")))
            if not text:
                self._json(400, {"error": "empty text"})
                return
            if self.path == "/text":
                pages = paginate(text)[:1]
                hold = 0
            else:
                pages = paginate(text)
                hold = 2.8
            if LOOP is None:
                self._json(503, {"error": "ble loop not running"})
                return
            fut = asyncio.run_coroutine_threadsafe(
                _enqueue_async(pages, hold), LOOP
            )
            n = fut.result(timeout=5)
            self._json(200, {"queued_pages": n, "pages": pages})
        elif self.path == "/ping":
            if LOOP is None:
                self._json(503, {"error": "ble loop not running"})
                return
            fut = asyncio.run_coroutine_threadsafe(HUD.ping(), LOOP)
            try:
                res = fut.result(timeout=6)
            except Exception:
                res = None
            self._json(200, {"pong": res})
        elif HUD.options.wifi and self.path == "/wifi":
            ssid = str(args.get("ssid", ""))
            password = str(args.get("password", ""))
            if not ssid:
                self._json(400, {"error": "ssid required"})
                return
            if any(c in ssid + password for c in "\t\r\n\0"):
                return self._json(400, {"error": "invalid credentials"})
            sent = confirmed = False
            if LOOP is not None:
                fut = asyncio.run_coroutine_threadsafe(
                    HUD.wifi_provision(ssid, password), LOOP
                )
                try:
                    sent, confirmed = fut.result(timeout=10)
                except Exception:
                    sent = confirmed = False
            saved = False
            if confirmed and HUD.options.save_creds:
                save_private(WIFI_CREDS_FILE, json.dumps({"ssid": ssid, "password": password}))
                saved = True
            self._json(200, {"saved": saved, "ble_sent": sent, "wifi_ok": confirmed})
        else:
            self._json(404, {"error": "not found"})


async def _enqueue_async(lines, hold=1.4):
    return HUD.enqueue(lines, hold)


def main(wifi):
    global HUD
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--port", default=os.getenv("SGH_SERIAL_PORT"))
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--address", default=os.getenv("SGH_BLE_ADDRESS"))
    parser.add_argument("--save-creds", action="store_true")
    if wifi:
        parser.add_argument("--bind", choices=["127.0.0.1", "0.0.0.0"], default="127.0.0.1")
    options = parser.parse_args()
    options.wifi = wifi
    if wifi and options.bind == "0.0.0.0":
        log("WARNING: LAN discovery and plaintext display enabled on all interfaces")
    if options.save_creds:
        log("WARNING: credentials saved in plaintext beside the server")
    HUD = Hud(options)
    t = threading.Thread(target=run_ble_thread, daemon=True)
    t.start()
    log(f"HTTP listening on 127.0.0.1:{HTTP_PORT}")
    ThreadingHTTPServer(("127.0.0.1", HTTP_PORT), Handler).serve_forever()
