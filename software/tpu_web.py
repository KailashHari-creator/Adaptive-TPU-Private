"""Serve a local ZedBoard TPU demo. Run beside the existing tpu_client.py."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import random
from threading import Lock
from urllib.parse import urlsplit

from tpu_client import PRECISIONS, Tensor, TpuClient, TpuError

MAX_DIMENSION = 64
MAX_REQUEST_BYTES = 128 * 1024


def integer(value, minimum, maximum, label):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer from {minimum} to {maximum}.")
    return value


def operands(payload):
    if not isinstance(payload, dict):
        raise ValueError("Expected a job object.")
    m, k, n = (integer(payload.get(axis), 1, MAX_DIMENSION, axis.upper())
               for axis in ("m", "k", "n"))
    mode = payload.get("mode")
    seed = None
    if mode == "random":
        bits = integer(payload.get("bits"), 8, 32, "Precision")
        if bits not in PRECISIONS:
            raise ValueError("Choose INT8, INT16 or INT32.")
        seed = integer(payload.get("seed"), 0, (1 << 32) - 1, "Seed")
        rng = random.Random(seed)
        bound = 1 << (bits - 1)
        a = [rng.randrange(-bound, bound) for _ in range(m * k)]
        b = [rng.randrange(-bound, bound) for _ in range(k * n)]
        if bits > 8:
            # Make even a single cell require the chosen input class.
            smaller = PRECISIONS[PRECISIONS.index(bits) - 1]
            a[0] = rng.randrange(1 << (smaller - 1), bound)
    elif mode == "manual":
        a, b = payload.get("a"), payload.get("b")
        for name, values, size in (("A", a, m * k), ("B", b, k * n)):
            if not isinstance(values, list) or len(values) != size:
                raise ValueError(f"{name} needs exactly {size} values.")
            for value in values:
                integer(value, -(1 << 31), (1 << 31) - 1, f"{name} value")
    else:
        raise ValueError("Choose random or manual inputs.")
    return m, k, n, a, b, seed


def compute(payload, open_client):
    m, k, n, a, b, seed = operands(payload)
    low = min(min(a), min(b))
    high = max(max(a), max(b))
    width = 1 + max(max(0, ~low).bit_length(), max(0, high).bit_length())
    required = next(bits for bits in PRECISIONS if width <= bits)

    with open_client() as client:
        before = client.info()
        if before.isolated:
            raise TpuError("The partition is isolated. Relaunch the full INT8 image and ELF.")
        result = client.matmul(Tensor((m, k), a), Tensor((k, n), b))
        after = client.info()
        if after.isolated or after.active_bits != result.precision:
            raise TpuError("The board's resident array did not match its job response.")

    c = result.data
    if result.shape != (m, n) or c is None or len(c) != m * n:
        raise TpuError("Unexpected result shape from the board.")
    for row in range(m):
        for col in range(n):
            expected = sum(a[row * k + q] * b[q * n + col] for q in range(k))
            if c[row * n + col] != expected:
                raise TpuError(f"CPU verification failed at C[{row}, {col}].")

    return {
        "m": m, "k": k, "n": n, "a": a, "b": b, "c": list(map(str, c)),
        "seed": seed, "low": low, "high": high, "width": width, "required": required,
        "before": before.active_bits, "selected": result.precision, "tile": result.tile_side,
        "switch_us": result.switch_us, "compute_us": result.accelerator_us,
        "elapsed_seconds": result.elapsed_seconds,
    }


def handler_for(open_client):
    board_lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, content, mime):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(content)

        def reply_json(self, status, payload):
            self.reply(status, json.dumps(payload).encode("utf-8"), "application/json")

        def do_GET(self):
            if urlsplit(self.path).path == "/":
                self.reply(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            else:
                self.reply_json(404, {"error": "Unknown endpoint."})

        def do_POST(self):
            if self.path != "/compute":
                self.reply_json(404, {"error": "Unknown endpoint."})
                return
            host = self.headers.get("Host", "")
            port = self.server.server_address[1]
            if (host not in (f"127.0.0.1:{port}", f"localhost:{port}") or
                self.headers.get("Origin") not in (None, f"http://{host}")):
                self.reply_json(403, {"error": "Use the local demo URL."})
                return
            if self.headers.get_content_type() != "application/json":
                self.reply_json(415, {"error": "Expected application/json."})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_REQUEST_BYTES:
                    raise ValueError("Request body is empty or too large.")
                payload = json.loads(self.rfile.read(size))
            except (ValueError, UnicodeError) as exc:
                self.reply_json(400, {"error": str(exc)})
                return
            if not board_lock.acquire(blocking=False):
                self.reply_json(409, {"error": "The board is already running a job."})
                return
            try:
                result = compute(payload, open_client)
            except ValueError as exc:
                self.reply_json(400, {"error": str(exc)})
            except ModuleNotFoundError as exc:
                if exc.name != "serial":
                    raise
                self.reply_json(503, {"error": "Install pyserial: py -3 -m pip install pyserial"})
            except (OSError, TpuError) as exc:
                self.reply_json(502, {"error": f"Board: {exc}"})
            else:
                self.reply_json(200, result)
            finally:
                board_lock.release()

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", help="ZedBoard USB-UART port, e.g. COM3")
    parser.add_argument("--http-port", type=int, default=8000)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.http_port),
                             handler_for(lambda: TpuClient.open(args.port))) as server:
        print(f"TPU lab: http://127.0.0.1:{server.server_port}  ·  UART {args.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Adaptive TPU Lab</title>
<style>
:root {
  color-scheme: dark;
  --bg: #10141b;
  --panel: #171d27;
  --line: #303849;
  --text: #eef3fb;
  --muted: #9caabf;
  --green: #99ecc8;
  --cyan: #82d6f2;
  --gold: #ffc284;
  --red: #ff9aa0;
}
* {
  box-sizing: border-box;
}
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font: 14px/1.5 system-ui,"Segoe UI",sans-serif;
}
main {
  max-width: 1440px;
  margin: auto;
  padding: 30px 32px 52px;
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  margin-bottom: 24px;
}
h1,h2,p {
  margin: 0;
}
h1 {
  font-size: clamp(26px,4vw,40px);
  letter-spacing: -.06em;
  line-height: 1.05;
}
h2 {
  font-size: 17px;
  font-weight: 640;
  letter-spacing: -.015em;
}
.muted {
  color: var(--muted);
}
.mono,output,td,.pe,.feed {
  font-family: ui-monospace,Consolas,monospace;
}
.status {
  max-width: 520px;
  text-align: right;
  font-size: 13px;
  color: var(--muted);
}
.status.good {
  color: var(--green);
}
.status.error {
  color: var(--red);
}
.layout {
  display: grid;
  grid-template-columns: minmax(260px,315px) minmax(0,1fr);
  gap: 18px;
  align-items: start;
}
.panel {
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--panel);
  padding: 18px;
}
.settings h2 {
  margin-bottom: 16px;
}
.dims {
  display: grid;
  grid-template-columns: repeat(3,minmax(0,1fr));
  gap: 8px;
}
label {
  display: block;
  color: var(--muted);
  font-size: 12px;
  font-weight: 650;
}
input,textarea,select,button {
  font: inherit;
}
input,textarea,select {
  width: 100%;
  border: 1px solid var(--line);
  background: #101620;
  color: var(--text);
  border-radius: 7px;
  padding: 8px;
}
input:focus,textarea:focus,select:focus,button:focus-visible {
  outline: 2px solid var(--cyan);
  outline-offset: 2px;
}
label input,label select,label textarea {
  margin-top: 4px;
}
.shape {
  font-size: 12px;
  margin: 8px 0 19px;
}
.seg {
  display: flex;
  background: #101620;
  border-radius: 8px;
  padding: 3px;
  border: 1px solid var(--line);
  gap: 4px;
  margin-bottom: 12px;
}
.seg button {
  flex: 1;
  border: 0;
  background: none;
  color: var(--muted);
}
.seg button[aria-pressed=true] {
  color: var(--text);
  background: #293547;
}
.random {
  display: grid;
  grid-template-columns: minmax(0,1fr) minmax(0,1.1fr);
  gap: 8px;
}
.manual label+label {
  margin-top: 8px;
}
textarea {
  resize: vertical;
  font-family: ui-monospace,Consolas,monospace;
  min-height: 72px;
}
button {
  cursor: pointer;
  border: 1px solid var(--line);
  background: #222c3a;
  color: var(--text);
  border-radius: 7px;
  padding: 7px 11px;
}
button:disabled {
  opacity: .45;
  cursor: default;
}
.primary {
  background: var(--green);
  color: #10201c;
  border-color: transparent;
  font-weight: 750;
}
.submit {
  width: 100%;
  margin-top: 16px;
}
.hint {
  font-size: 12px;
  margin: 8px 0 0;
}
[hidden] {
  display: none!important;
}
.workspace {
  min-width: 0;
}
.twin-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
}
.phase {
  display: grid;
  grid-template-columns: repeat(4,1fr);
  gap: 5px;
  list-style: none;
  margin: 0 0 12px;
  padding: 0;
}
.phase li {
  font-size: 12px;
  color: var(--muted);
  border-bottom: 2px solid var(--line);
  padding: 4px 1px;
}
.phase li.active {
  color: var(--green);
  border-color: var(--green);
}
.rms {
  display: grid;
  grid-template-columns: repeat(3,minmax(0,1fr));
  gap: 8px;
  margin-bottom: 12px;
}
.rm {
  padding: 7px 10px;
  background: #111722;
  border: 1px solid var(--line);
  border-radius: 8px;
  color: var(--muted);
  font-size: 12px;
  white-space: nowrap;
}
.rm b {
  font-size: 14px;
  color: var(--text);
}
.rm.selected {
  border-color: #6bb99b;
  color: var(--green);
}
.rm.switching {
  border-color: var(--gold);
  color: var(--gold);
  animation: flash .75s ease-in-out infinite alternate;
}
@keyframes flash {
  to {
    background: #3b2d23;
  }
}
.scene {
  display: grid;
  grid-template-columns: minmax(220px,1fr) minmax(175px,.68fr);
  gap: 16px;
  align-items: center;
}
.chip {
  display: grid;
  grid-template-columns: 52px minmax(0,1fr);
  grid-template-rows: 30px auto;
  gap: 4px;
  max-width: 610px;
  width: 100%;
  margin: auto;
}
.corner {
  display: grid;
  place-content: center;
  color: var(--muted);
  font-size: 11px;
}
.bfeed,.grid {
  display: grid;
  grid-template-columns: repeat(var(--side,8),minmax(0,1fr));
  gap: 3px;
}
.afeed {
  display: grid;
  grid-template-rows: repeat(var(--side,8),minmax(0,1fr));
  gap: 3px;
}
.feed {
  display: grid;
  place-items: center;
  min-width: 0;
  font-size: clamp(8px,.82vw,13px);
  color: var(--muted);
  border-radius: 4px;
  background: #111722;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.feed.a {
  color: var(--cyan);
  background: #223748;
}
.feed.b {
  color: var(--gold);
  background: #3a2d23;
}
.pe {
  display: grid;
  place-items: center;
  min-width: 0;
  height: clamp(29px,4vw,47px);
  font-size: clamp(8px,.86vw,13px);
  border: 1px solid #323e51;
  border-radius: 5px;
  background: #192435;
  color: #b4c5dc;
  overflow: hidden;
}
.pe.live {
  background: #24534e;
  border-color: #83dabc;
  color: #eefcf6;
}
.pe.pad {
  background: #141b26;
  color: #67798d;
  border-color: #263041;
}
.pe.done {
  color: var(--green);
}
.pe.coord {
  color: #8396af;
}
.facts {
  align-self: stretch;
  background: #111722;
  border: 1px solid var(--line);
  border-radius: 9px;
  padding: 12px;
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 7px;
}
.facts strong {
  font-size: 15px;
}
.facts .mono {
  font-size: 12px;
  overflow-wrap: anywhere;
  color: var(--cyan);
}
.facts p {
  font-size: 12px;
}
.playback {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 13px;
}
.playback input {
  width: auto;
  flex: 1;
  min-width: 110px;
  accent-color: var(--green);
  padding: 0;
}
.playback select {
  width: auto;
  padding: 6px;
}
.playback output {
  color: var(--muted);
  font-size: 11px;
}
.metrics {
  margin-top: 14px;
  display: grid;
  grid-template-columns: repeat(4,1fr);
  gap: 8px;
}
.metric {
  min-width: 0;
  padding: 8px 11px;
  background: #111722;
  border: 1px solid var(--line);
  border-radius: 8px;
  font-size: 12px;
  color: var(--muted);
}
.metric b {
  display: block;
  font-size: 14px;
  color: var(--text);
  overflow-wrap: anywhere;
}
.mat-panel {
  margin-top: 14px;
}
.matrix-grid {
  display: grid;
  grid-template-columns: repeat(3,minmax(0,1fr));
  gap: 10px;
  margin-top: 10px;
}
.table-wrap {
  overflow: auto;
  max-height: 225px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: #111722;
}
.table-wrap table {
  border-collapse: collapse;
  width: 100%;
  font-size: 11px;
}
td {
  padding: 4px 7px;
  text-align: right;
  white-space: nowrap;
  border: 1px solid #253143;
}
td.mark {
  background: #214052;
  color: #bcecff;
}
td.selected {
  background: #254b44;
  color: #c7fae5;
}
.table-name {
  font-size: 12px;
  margin: 0 0 4px;
}
.k-note {
  margin-top: 10px;
  font-size: 12px;
}
@media(max-width:1050px) {
  .scene {
    grid-template-columns: minmax(0,1fr);
  }
  .facts {
    min-height: 90px;
  }
  .matrix-grid {
    grid-template-columns: minmax(0,1fr);
  }
}
@media(max-width:720px) {
  main {
    padding: 19px 12px 32px;
  }
  header {
    align-items: start;
    flex-direction: column;
  }
  .status {
    text-align: left;
  }
  .layout {
    grid-template-columns: 1fr;
  }
  .metrics {
    grid-template-columns: repeat(2,1fr);
  }
  .chip {
    grid-template-columns: 40px minmax(0,1fr);
  }
}
@media(prefers-reduced-motion:reduce) {
  .rm.switching {
    animation: none;
  }
}
</style>
</head>
<body>
<main>
<header>
  <div><h1>Adaptive TPU Lab</h1><p class="muted">ZedBoard · Integer matrix multiplication</p></div>
  <p id="status" class="status" role="status" aria-live="polite">Ready to submit a job</p>
</header>
<div class="layout">
<form class="panel settings" id="job">
  <h2>Matrix job</h2>
  <div class="dims">
    <label>M · Rows<input id="m" type="number" min="1" max="64" value="9" required></label>
    <label>K · Shared<input id="k" type="number" min="1" max="64" value="11" required></label>
    <label>N · Columns<input id="n" type="number" min="1" max="64" value="7" required></label>
  </div>
  <p class="shape muted mono" id="shape">A 9×11 · B 11×7 · C 9×7</p>
  <div class="seg" aria-label="Operand source">
    <button id="random-mode" type="button" aria-pressed="true">Seeded random</button>
    <button id="manual-mode" type="button" aria-pressed="false">Enter values</button>
  </div>
  <div id="random" class="random">
    <label>Input range<select id="bits"><option value="8">INT8</option><option value="16">INT16</option><option value="32">INT32</option></select></label>
    <label>Seed<input id="seed" type="number" min="0" max="4294967295" value="42" required></label>
  </div>
  <div id="manual" class="manual" hidden>
    <label id="a-label">Matrix A<textarea id="a" aria-label="Matrix A" spellcheck="false" placeholder="Enter integers in row order"></textarea></label>
    <label id="b-label">Matrix B<textarea id="b" aria-label="Matrix B" spellcheck="false" placeholder="Enter integers in row order"></textarea></label>
    <p class="hint muted">Use spaces, commas or line breaks between signed integers.</p>
  </div>
  <button class="primary submit" id="submit" type="submit">Compute on ZedBoard</button>
  <p class="hint muted">Playback begins after the board returns its result.</p>
</form>
<section class="workspace">
  <div class="panel">
    <div class="twin-head"><h2>Systolic array</h2><span class="muted" id="cycle">Playback preview</span></div>
    <ol class="phase" id="phases"><li>Input range</li><li>Configure</li><li>Accumulate</li><li>Result</li></ol>
    <div class="rms" id="rms"></div>
    <div class="scene">
      <div class="chip" id="chip">
        <div class="corner">B ↓<br>A →</div><div class="bfeed" id="bfeed"></div>
        <div class="afeed" id="afeed"></div><div class="grid" id="grid"></div>
      </div>
      <div class="facts" aria-live="off">
        <strong id="stage">Waiting for a job</strong>
        <p class="mono" id="slices">A moves right · B moves down</p>
        <p class="muted" id="explain">PE cells show reconstructed local sums. Final matrix values come from the board.</p>
      </div>
    </div>
    <div class="playback">
      <button id="play" disabled>Play</button>
      <button id="step" disabled>Step</button>
      <button id="restart" disabled>Restart</button>
      <label><span class="sr">Speed</span><select id="speed"><option value="cycle">Cycle</option><option value="tile">Tile</option><option value="fast">Fast tiles</option></select></label>
      <input type="range" id="seek" min="0" value="0" max="0" disabled aria-label="Playback position">
      <output id="position">—</output>
    </div>
    <div class="metrics">
      <div class="metric">Input precision<b id="precision">—</b></div>
      <div class="metric">PCAP switch<b id="pcap">—</b></div>
      <div class="metric">Accelerator + AXI<b id="compute">—</b></div>
      <div class="metric">UART round trip<b id="uart">—</b></div>
    </div>
  </div>
  <div class="panel mat-panel">
    <h2>Operand and result matrices</h2>
    <div class="matrix-grid">
      <div><p class="table-name muted" id="a-name">A</p><div class="table-wrap" id="table-a"></div></div>
      <div><p class="table-name muted" id="b-name">B</p><div class="table-wrap" id="table-b"></div></div>
      <div><p class="table-name muted" id="c-name">C · board output</p><div class="table-wrap" id="table-c"></div></div>
    </div>
    <p class="k-note muted" id="tiling">The matrix slices for the current tile will be highlighted during playback.</p>
  </div>
</section>
</div>
</main>
<script>
"use strict";
const el = id => document.getElementById(id);
const rms = [{bits:8,side:8},{bits:16,side:4},{bits:32,side:2}];
let job = null, mode = "random", pos = 0, end = 0, timer = null;
let gridSide = 0, previousTile = null, tableCells = {};
const phases = [...el("phases").children];

function updateShape() {
  const m = Number(el("m").value), k = Number(el("k").value), n = Number(el("n").value);
  el("shape").textContent = "A " + m + "×" + k + " · B " + k + "×" + n + " · C " + m + "×" + n;
  el("a").placeholder = (m*k) + " integers · " + m + " rows by " + k + " columns";
  el("b").placeholder = (k*n) + " integers · " + k + " rows by " + n + " columns";
}
for (const id of ["m","k","n"]) el(id).addEventListener("input", updateShape);
function setMode(value) {
  mode = value;
  for (const key of ["random", "manual"]) {
    el(key).hidden = key !== mode;
    el(key+"-mode").setAttribute("aria-pressed", key === mode);
  }
  el("seed").disabled = mode === "manual";
}
for (const key of ["random","manual"]) el(key+"-mode").onclick = () => setMode(key);

function readMatrix(id, count) {
  const raw = el(id).value.trim();
  const tokens = raw ? raw.split(/[\s,]+/).filter(Boolean) : [];
  if (tokens.length !== count) throw new Error(id.toUpperCase() + " needs " + count + " integers, received " + tokens.length + ".");
  return tokens.map(token => {
    if (!/^[+-]?\d+$/.test(token)) throw new Error("Invalid integer: " + token);
    const value = Number(token);
    if (!Number.isSafeInteger(value) || value < -2147483648 || value > 2147483647)
      throw new Error("Enter signed INT32 values.");
    return value;
  });
}
function status(message, kind = "") {
  el("status").textContent = message;
  el("status").className = "status " + kind;
}

el("job").onsubmit = async event => {
  event.preventDefault();
  if (el("submit").disabled) return;
  const m = Number(el("m").value), k = Number(el("k").value), n = Number(el("n").value);
  const payload = {m, k, n, mode};
  try {
    if (mode === "manual") {
      payload.a = readMatrix("a", m*k);
      payload.b = readMatrix("b", k*n);
    } else {
      payload.bits = Number(el("bits").value);
      payload.seed = Number(el("seed").value);
    }
  } catch (error) {
    status(error.message, "error");
    return;
  }
  stop();
  el("submit").disabled = true;
  status("Board is computing the job over UART…");
  try {
    const response = await fetch("/compute", {method:"POST", headers:{"Content-Type":"application/json"},
                                             body:JSON.stringify(payload)});
    const outcome = await response.json();
    if (!response.ok) throw new Error(outcome.error || "Board request failed.");
    load(outcome);
    status((outcome.m*outcome.n) + " FPGA outputs verified against Python.", "good");
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) start();
  } catch (error) {
    status(error.message, "error");
  } finally {
    el("submit").disabled = false;
  }
};

function load(outcome) {
  job = outcome;
  job.nr = Math.ceil(job.m/job.tile);
  job.nc = Math.ceil(job.n/job.tile);
  job.nk = Math.ceil(job.k/job.tile);
  job.launches = job.nr*job.nc*job.nk;
  job.cycles = 3*job.tile-2;
  // Three prelude frames (inspect, select, settle), followed by PE cycles
  // and a spill/commit frame for each hardware launch.
  job.frames = job.cycles+1;
  end = 3 + job.launches*job.frames;
  pos = 0;
  previousTile = null;
  el("seek").max = String(end);
  for (const id of ["play", "step", "restart", "seek"]) el(id).disabled = false;
  el("precision").textContent = job.width+" bits · INT"+job.required+" minimum";
  el("pcap").textContent = job.before === job.selected ? "Already resident" : (job.switch_us/1000).toFixed(2)+" ms";
  el("compute").textContent = (job.compute_us/1000).toFixed(2)+" ms";
  el("uart").textContent = (job.elapsed_seconds*1000).toFixed(1)+" ms";
  buildTable("a",job.m,job.k,job.a);
  buildTable("b",job.k,job.n,job.b);
  buildTable("c",job.m,job.n,null);
  el("a-name").textContent = "A · "+job.m+"×"+job.k;
  el("b-name").textContent = "B · "+job.k+"×"+job.n;
  el("c-name").textContent = "C · "+job.m+"×"+job.n+" · FPGA result";
  el("tiling").textContent = job.nr+" row tiles × "+job.nc+" column tiles × "+job.nk+
    " K chunks = "+job.launches+" launches. Edge tiles are zero-padded.";
  render();
}

function buildTable(key, rows, cols, values) {
  const table = document.createElement("table");
  table.setAttribute("aria-label", "Matrix "+key.toUpperCase());
  const body = table.createTBody();
  const cells = [];
  for (let i=0;i<rows;i++) {
    const row = body.insertRow();
    for (let j=0;j<cols;j++) {
      const cell = row.insertCell();
      cell.textContent = values ? String(values[i*cols+j]) : "·";
      cells.push(cell);
    }
  }
  el("table-"+key).replaceChildren(table);
  tableCells[key] = cells;
}

function buildChip(side) {
  if (side === gridSide) return;
  gridSide = side;
  el("chip").style.setProperty("--side", side);
  for (const [id,count,style] of [["grid",side*side,"pe"],["afeed",side,"feed"],["bfeed",side,"feed"]]) {
    const fragment = document.createDocumentFragment();
    for (let i=0;i<count;i++) {
      const div = document.createElement("div");
      div.className = style;
      fragment.append(div);
    }
    el(id).replaceChildren(fragment);
  }
}

function setModule(active, switching = false) {
  el("rms").replaceChildren(...rms.map(({bits,side}) => {
    const box = document.createElement("div");
    box.className = "rm"+(bits === active ? (switching ? " switching" : " selected") : "");
    const label = document.createElement("b");
    label.textContent = "INT"+bits;
    box.append(label, " · "+side+"×"+side);
    return box;
  }));
}

function tileAt(launch) {
  const output = Math.floor(launch/job.nk);
  const row = Math.floor(output/job.nc)*job.tile;
  const col = (output%job.nc)*job.tile;
  const inner = (launch%job.nk)*job.tile;
  return {row, col, inner, rows:Math.min(job.tile,job.m-row), cols:Math.min(job.tile,job.n-col),
          depth:Math.min(job.tile,job.k-inner), output};
}

function matrixPlayback(tile, doneTiles) {
  const key = tile ? [tile.row,tile.col,tile.inner,doneTiles].join(",") : "none,"+doneTiles;
  if (key === previousTile) return;
  previousTile = key;
  for (const [name, cols, r, c, h, w] of [
    ["a",job.k,tile?.row,tile?.inner,tile?.rows,tile?.depth],
    ["b",job.n,tile?.inner,tile?.col,tile?.depth,tile?.cols],
    ["c",job.n,tile?.row,tile?.col,tile?.rows,tile?.cols]]) {
    tableCells[name].forEach((cell,index) => {
      const i=Math.floor(index/cols), j=index%cols;
      const mark = tile && i>=r && i<r+h && j>=c && j<c+w;
      cell.className = mark ? (name==="c" ? "selected" : "mark") : "";
      if (name==="c") {
        const outTile = Math.floor(i/job.tile)*job.nc + Math.floor(j/job.tile);
        cell.textContent = outTile < doneTiles ? job.c[index] : "·";
      }
    });
  }
}
function productPrefix(row,col,from,to) {
  let sum = 0n;
  for (let q=from;q<to;q++) sum += BigInt(job.a[row*job.k+q])*BigInt(job.b[q*job.n+col]);
  return sum;
}
function setCell(cell, value, css, title = "") {
  cell.className = css;
  cell.textContent = value;
  cell.title = title;
}

function renderChip(tile, cycle, done) {
  const side = gridSide;
  const pa = el("afeed").children, pb = el("bfeed").children, cells=el("grid").children;
  for (let i=0;i<side;i++) {
    const q = cycle-i;
    const a = tile && q>=0 && q<side && !done && cycle<job.cycles;
    setCell(pa[i], a ? (i<tile.rows && q<tile.depth ? job.a[(tile.row+i)*job.k+tile.inner+q] : "0") : "→", "feed"+(a?" a":""));
    setCell(pb[i], a ? (i<tile.cols && q<tile.depth ? job.b[(tile.inner+q)*job.n+tile.col+i] : "0") : "↓", "feed"+(a?" b":""));
  }
  for (let i=0;i<side;i++) for (let j=0;j<side;j++) {
    const cell=cells[i*side+j];
    if (!tile) {
      setCell(cell, done ? "✓" : i+","+j, done ? "pe done":"pe coord");
      continue;
    }
    if (i>=tile.rows || j>=tile.cols) {
      setCell(cell, "pad", "pe pad");
      continue;
    }
    const q = cycle-i-j, count=Math.max(0,Math.min(tile.depth,q+1));
    const row=tile.row+i, col=tile.col+j;
    const spill=cycle===job.cycles;
    const partial=productPrefix(row,col,tile.inner,tile.inner+count);
    const sum=spill ? productPrefix(row,col,0,tile.inner+tile.depth) : partial;
    const live=!spill && q>=0 && q<tile.depth;
    setCell(cell, sum.toString(), "pe"+(live?" live":spill?" done":""),
            "C["+row+", "+col+"] · "+(spill ? "accumulated output tile: " : "PE partial sum: ")+sum);
  }
}

function render() {
  if (!job) {buildChip(8); setModule(null); renderChip(null,0,false);return;}
  const phase = pos<3 ? pos===0 ? 0 : 1 : pos>=end ? 3 : 2;
  phases.forEach((p,i) => p.classList.toggle("active",i===phase));
  const switched = job.before!==job.selected;
  const active = pos===0 ? job.before : job.selected;
  setModule(active,pos===1 && switched);
  buildChip(rms.find(r=>r.bits===active)?.side ?? job.tile);
  el("seek").value=String(pos);
  el("position").value=pos+"/"+end;
  if (pos<3) {
    matrixPlayback(null,0);
    renderChip(null,0,false);
    el("cycle").textContent="Playback · "+(pos===0?"input analysis":"configuration");
    el("stage").textContent=pos===0?"Recognized integer range":switched?"INT"+(job.before ?? "?")+" → INT"+job.selected:"INT"+job.selected+" already resident";
    el("slices").textContent=pos===0?"["+job.low+", "+job.high+"] · "+job.width+" signed bits":
      switched?"DDR partial → PCAP → reconfigurable partition":"Continue with the selected array";
    el("explain").textContent=pos===0?"The runtime chooses from the installed precisions and may reuse a wider resident array.": 
      "The selected RM was read back from the board after the job.";
    return;
  }
  if (pos===end) {
    matrixPlayback(null,job.nr*job.nc);
    renderChip(null,0,true);
    el("cycle").textContent="Playback complete";
    el("stage").textContent="FPGA output verified";
    el("slices").textContent=job.m*job.n+" / "+job.m*job.n+" exact matches";
    el("explain").textContent="C shows the returned board values. Restart to replay or submit another job.";
    return;
  }
  const offset=pos-3, launch=Math.floor(offset/job.frames), cycle=offset%job.frames;
  const tile=tileAt(launch), spill=cycle===job.cycles;
  const lastChunk=launch%job.nk===job.nk-1;
  matrixPlayback(tile,tile.output+(spill && lastChunk ? 1 : 0));
  renderChip(tile,cycle,false);
  const {row,col,inner,rows,cols,depth}=tile;
  el("cycle").textContent="Launch "+(launch+1)+"/"+job.launches+" · "+(spill?"accumulate tile":"wavefront "+(cycle+1)+"/"+job.cycles);
  el("stage").textContent=(spill && lastChunk?"Commit ":"C tile ")+"["+row+":"+(row+rows)+", "+col+":"+(col+cols)+"]";
  el("slices").textContent="A["+row+":"+(row+rows)+", "+inner+":"+(inner+depth)+"] × B["+inner+":"+(inner+depth)+", "+col+":"+(col+cols)+"]";
  el("explain").textContent=spill?"Cells now show the accumulated tile through K="+(inner+depth)+
    (lastChunk?". The returned board values are revealed in C.":". More K chunks remain."):
    "Lit cells multiply and accumulate on the reconstructed wavefront. Padded lanes carry zero.";
}

function stop(){clearInterval(timer);timer=null;el("play").textContent="Play";}
function start(){
  if (!job) return;
  if (pos===end) {pos=0;render();}
  stop();
  el("play").textContent="Pause";
  timer=setInterval(()=>{
    if (pos<3 || el("speed").value==="cycle") pos++;
    else {
      const next=3+(Math.floor((pos-3)/job.frames)+1)*job.frames;
      const step=el("speed").value==="fast" ? 3*job.frames : 0;
      const preSpill=next-1;
      pos=pos<preSpill?Math.min(end-1,preSpill+step):Math.min(end,next+step);
    }
    pos=Math.min(end,pos);
    render();
    if(pos===end)stop();
  },el("speed").value==="cycle"?135:el("speed").value==="tile"?280:85);
}
el("play").onclick=()=>timer!==null?stop():start();
el("step").onclick=()=>{stop();pos=Math.min(end,pos+1);render();};
el("restart").onclick=()=>{stop();pos=0;render();};
el("seek").oninput=()=>{stop();pos=Number(el("seek").value);render();};
el("speed").onchange=()=>{if(timer!==null)start();};
updateShape();
render();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
