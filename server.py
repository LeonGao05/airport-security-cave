#!/usr/bin/env python3
"""
WebXR HTTPS Development Server for macOS & Meta Quest.

Usage:
    python3 server.py [port] [-f TARGET_FILE]

Example:
    python3 server.py 8443 -f cave-xr-editor.html

Serves the folder it is started in over HTTPS (WebXR needs it).
Extra endpoints used by the CAVE editor / Quest page:
    GET  /api/projects      list of *.json project files in this folder
    GET  /api/info          this computer's LAN address (for the Quest link)
    PUT  /<name>.json       save a project into this folder ("Publish to server")
    GET  /api/live          version of _live.json, the computer's current project (live sync)
    GET|HEAD|PUT /api/blob/<sha256>   big model / image data stored once by content (.cave_blobs/)
    GET|PUT /api/control    the computer starts / pauses / resets the task in the headset (kept in memory)
    GET|PUT /api/status     the headset reports how the task goes, for the computer (kept in memory)
    POST /api/results       one attempt of the bus task -> a row in bus_results.csv (GET: the latest rows)
Note: anyone on the same network can reach this server while it runs.
"""

import argparse
import csv
import subprocess
import hashlib
import http.server
import ipaddress
import json
import os
import re
import socket
import ssl
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

CERT_FILE = "localhost.pem"
KEY_FILE = "localhost-key.pem"
MAX_UPLOAD = 2 * 1024 * 1024 * 1024  # 2 GB
NAME_OK = re.compile(r"^[^/\\:*?\"<>|\x00-\x1f]+\.json$", re.IGNORECASE)
HASH_OK = re.compile(r"^[0-9a-f]{64}$")
BLOB_DIR = Path(".cave_blobs")
LIVE_FILE = "_live.json"
RESULTS_FILE = "bus_results.csv"
QUIET = ("/api/live", "/api/projects", "/api/info", "/api/blob/", "/_live.json", "/api/control", "/api/status", "/api/results")
FEATURES = ["live", "blob", "control", "status", "results"]
STATE = {"control": {"seq": 0}, "status": None, "status_at": 0.0}
LOCK = threading.Lock()


def generate_self_signed_cert():
  """Generates a self-signed SSL certificate required for WebXR."""
  try:
    from datetime import datetime, timedelta, timezone

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
  except ImportError:
    print("[!] 'cryptography' package missing. Installing...")
    subprocess.run([sys.executable, "-m", "pip", "install", "cryptography"])   # (works with spaces in the path)
    from datetime import datetime, timedelta, timezone

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

  print("[*] Generating SSL certificate for HTTPS/WebXR...")
  key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
  subject = issuer = x509.Name(
      [x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]
  )

  cert = (
      x509.CertificateBuilder()
      .subject_name(subject)
      .issuer_name(issuer)
      .public_key(key.public_key())
      .serial_number(x509.random_serial_number())
      .not_valid_before(datetime.now(timezone.utc))
      .not_valid_after(datetime.now(timezone.utc) + timedelta(days=365))
      .add_extension(
          x509.SubjectAlternativeName([
              x509.DNSName("localhost"),
              x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
          ]),
          critical=False,
      )
      .sign(key, hashes.SHA256())
  )

  with open(KEY_FILE, "wb") as f:
    f.write(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )

  with open(CERT_FILE, "wb") as f:
    f.write(cert.public_bytes(serialization.Encoding.PEM))

  print(f"[+] Saved certificate: {CERT_FILE}\n")


def get_local_ip():
  """Finds your Mac's LAN IP address."""
  s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
  try:
    s.connect(("8.8.8.8", 80))
    local_ip = s.getsockname()[0]
  except Exception:
    local_ip = "127.0.0.1"
  finally:
    s.close()
  return local_ip


def make_custom_handler(target_file=None, port=8443):
  class WebXRHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):

    def _send_json(self, obj, code=200):
      body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
      self.send_response(code)
      self.send_header("Content-Type", "application/json; charset=utf-8")
      self.send_header("Content-Length", str(len(body)))
      self.end_headers()
      self.wfile.write(body)

    def log_message(self, fmt, *args):
      # the Quest asks for /api/live every 2 s; keep the terminal readable
      if any(urlparse(self.path).path.startswith(q) for q in QUIET):
        return
      super().log_message(fmt, *args)

    def _blob_path(self, path):
      h = path[len("/api/blob/"):]
      return (BLOB_DIR / f"{h}.txt") if HASH_OK.match(h) else None

    def do_HEAD(self):
      path = urlparse(self.path).path
      if path.startswith("/api/blob/"):
        f = self._blob_path(path)
        self.send_response(200 if f and f.exists() else 404)
        self.send_header("Content-Length", str(f.stat().st_size) if f and f.exists() else "0")
        self.end_headers()
        return
      return super().do_HEAD()

    def do_GET(self):
      path = urlparse(self.path).path
      if path == "/api/live":
        p = Path(LIVE_FILE)
        if not p.exists():
          return self._send_json({"exists": False})
        st = p.stat()
        return self._send_json({"exists": True, "version": str(st.st_mtime_ns), "mtime": st.st_mtime, "size": st.st_size})
      if path.startswith("/api/blob/"):
        f = self._blob_path(path)
        if not f or not f.exists():
          return self._send_json({"error": "no such blob"}, 404)
        size = f.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(size))
        self._immutable = True                       # content-addressed: safe to cache forever
        self.end_headers()
        with open(f, "rb") as src:
          while True:
            chunk = src.read(1 << 20)
            if not chunk:
              break
            self.wfile.write(chunk)
        return
      if path == "/api/projects":
        items = []
        for p in Path(".").iterdir():
          if p.is_file() and p.suffix.lower() == ".json" and not p.name.startswith("."):
            st = p.stat()
            items.append({"name": p.name, "size": st.st_size, "mtime": int(st.st_mtime)})
        items.sort(key=lambda x: -x["mtime"])
        return self._send_json(items)
      if path == "/api/info":
        return self._send_json({"ip": get_local_ip(), "port": port, "features": FEATURES})
      if path == "/api/control":
        with LOCK:
          return self._send_json(STATE["control"])
      if path == "/api/status":
        with LOCK:
          st, at = STATE["status"], STATE["status_at"]
        if not st:
          return self._send_json({})
        return self._send_json(dict(st, age=round(time.time() - at, 2)))
      if path == "/api/results":
        return self._send_json(self._latest_results(urlparse(self.path).query))
      if target_file and path in ("/", ""):
        query = urlparse(self.path).query
        self.path = f"/{target_file}" + (f"?{query}" if query else "")
      return super().do_GET()

    def _put_blob(self, path):
      f = self._blob_path(path)
      if not f:
        return self._send_json({"error": "bad blob id"}, 400)
      try:
        length = int(self.headers.get("Content-Length", "0"))
      except ValueError:
        length = 0
      if length <= 0 or length > MAX_UPLOAD:
        return self._send_json({"error": "bad size"}, 413)
      BLOB_DIR.mkdir(exist_ok=True)
      tmp = BLOB_DIR / f".{f.name}.uploading"
      digest = hashlib.sha256()
      left = length
      with open(tmp, "wb") as out:
        while left > 0:
          chunk = self.rfile.read(min(1 << 20, left))
          if not chunk:
            break
          digest.update(chunk)
          out.write(chunk)
          left -= len(chunk)
      if left or digest.hexdigest() != f.stem:
        tmp.unlink(missing_ok=True)
        return self._send_json({"error": "upload interrupted or content does not match its id"}, 400)
      os.replace(tmp, f)
      print(f"[+] Stored model data {f.stem[:10]}… ({length / 1e6:.1f} MB)")
      return self._send_json({"stored": f.stem, "size": length}, 201)

    def _read_json(self, limit):
      try:
        length = int(self.headers.get("Content-Length", "0"))
      except ValueError:
        length = 0
      if length <= 0 or length > limit:
        return None
      try:
        obj = json.loads(self.rfile.read(length).decode("utf-8"))
      except (ValueError, UnicodeDecodeError):
        return None
      return obj if isinstance(obj, dict) else None

    def _latest_results(self, query):
      n = 8
      for part in query.split("&"):
        if part.startswith("n="):
          try:
            n = max(1, min(200, int(part[2:])))
          except ValueError:
            pass
      p = Path(RESULTS_FILE)
      if not p.exists():
        return []
      with LOCK, open(p, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
      return rows[-n:][::-1]

    def _append_result(self, row):
      p = Path(RESULTS_FILE)
      with LOCK:
        if p.exists() and p.stat().st_size > 0:
          with open(p, newline="", encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
          header = rows[0] if rows else list(row.keys())
          extra = [k for k in row.keys() if k not in header]
          if extra:                                       # a newer page logs more columns: rewrite the file with the longer header
            header = header + extra
            with open(p, "w", newline="", encoding="utf-8-sig") as f:
              w = csv.writer(f)
              w.writerow(header)
              for r in rows[1:]:
                w.writerow(r + [""] * (len(header) - len(r)))
          mode, enc, write_header = "a", "utf-8", False
        else:
          header, mode, enc, write_header = list(row.keys()), "w", "utf-8-sig", True   # BOM: Excel shows the Chinese text
        with open(p, mode, newline="", encoding=enc) as f:
          w = csv.writer(f)
          if write_header:
            w.writerow(header)
          w.writerow(["" if row.get(k) is None else row.get(k) for k in header])
      print(f"[+] Bus task: {row.get('outcome', '?')} ({row.get('device', '')} {row.get('participant', '')}) -> {RESULTS_FILE}")

    def do_PUT(self):
      path = urlparse(self.path).path
      if path.startswith("/api/blob/"):
        return self._put_blob(path)
      if path in ("/api/control", "/api/status"):
        obj = self._read_json(64 * 1024)
        if obj is None:
          return self._send_json({"error": "bad json"}, 400)
        with LOCK:
          if path == "/api/control":
            STATE["control"] = obj
          else:
            STATE["status"], STATE["status_at"] = obj, time.time()
        return self._send_json({"ok": True})
      if path == "/api/results":
        return self.do_POST()
      name = unquote(urlparse(self.path).path).lstrip("/")
      if "/" in name or "\\" in name or not NAME_OK.match(name):
        return self._send_json({"error": "only <name>.json in this folder"}, 400)
      try:
        length = int(self.headers.get("Content-Length", "0"))
      except ValueError:
        length = 0
      if length <= 0 or length > MAX_UPLOAD:
        return self._send_json({"error": "bad size"}, 413)
      tmp = Path(f".{name}.uploading")
      left = length
      with open(tmp, "wb") as f:
        while left > 0:
          chunk = self.rfile.read(min(1 << 20, left))
          if not chunk:
            break
          f.write(chunk)
          left -= len(chunk)
      if left:
        tmp.unlink(missing_ok=True)
        return self._send_json({"error": "upload interrupted"}, 400)
      os.replace(tmp, name)
      if name == LIVE_FILE:
        print(f"[~] Live scene from the computer updated ({length / 1e3:.0f} KB)")
      else:
        print(f"[+] Saved project: {name} ({length / 1e6:.1f} MB)")
      return self._send_json({"saved": name, "size": length}, 201)

    def do_POST(self):
      if urlparse(self.path).path == "/api/results":
        row = self._read_json(64 * 1024)
        if row is None:
          return self._send_json({"error": "bad json"}, 400)
        self._append_result({str(k)[:40]: (v if isinstance(v, (int, float)) else str(v)[:200]) for k, v in row.items()})
        return self._send_json({"saved": RESULTS_FILE}, 201)
      return self.do_PUT()

    def do_OPTIONS(self):
      self.send_response(204)
      self.send_header("Access-Control-Allow-Methods", "GET, HEAD, PUT, POST, OPTIONS")
      self.send_header("Access-Control-Allow-Headers", "Content-Type")
      self.end_headers()

    def end_headers(self):
      # Disable caching so file edits load instantly on refresh (content-addressed blobs excepted)
      if getattr(self, "_immutable", False):
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self._immutable = False
      else:
        self.send_header(
            "Cache-Control", "no-store, no-cache, must-revalidate, max-age=0"
        )
      self.send_header("Access-Control-Allow-Origin", "*")
      super().end_headers()

  return WebXRHTTPRequestHandler


def run_server():
  # Windows consoles may not print emoji or Chinese: never let a print stop the server
  for stream in (sys.stdout, sys.stderr):
    try:
      stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
      pass
  os.chdir(os.path.dirname(os.path.abspath(__file__)))   # serve the folder this file is in
  parser = argparse.ArgumentParser(description="WebXR Dev HTTPS Server")
  parser.add_argument("port", nargs="?", type=int, default=8443)
  parser.add_argument("-f", "--file", type=str, default="cave-xr-editor.html" if Path("cave-xr-editor.html").exists() else "index.html")
  args = parser.parse_args()

  if not (Path(CERT_FILE).exists() and Path(KEY_FILE).exists()):
    generate_self_signed_cert()

  context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
  context.load_cert_chain(certfile=CERT_FILE, keyfile=KEY_FILE)

  handler_class = make_custom_handler(args.file, args.port)
  server_address = ("0.0.0.0", args.port)
  httpd = http.server.ThreadingHTTPServer(server_address, handler_class)
  httpd.socket = context.wrap_socket(httpd.socket, server_side=True)

  local_ip = get_local_ip()

  print("=" * 60)
  print("🚀 WebXR Server Running!")
  print("=" * 60)
  print(f" 💻 Mac Browser:   https://localhost:{args.port}")
  print(f" 🥽 Quest Browser: https://{local_ip}:{args.port}")
  print("=" * 60)
  print("Press Ctrl+C to stop.\n")

  try:
    httpd.serve_forever()
  except KeyboardInterrupt:
    print("\n[*] Server stopped.")


if __name__ == "__main__":
  run_server()
