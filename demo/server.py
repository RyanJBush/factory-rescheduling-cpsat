"""Local demo server (standard library only).

    python demo/server.py [--port 8000]      then open http://127.0.0.1:8000

Serves the page and one endpoint, /api/solve, which builds a NEW demo-only scenario and reschedules it. The endpoint uses
its own seed range, accepts only the listed choices, runs one solve at a time and writes nothing to disk.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "src"), str(HERE)]
from compact import compact  # noqa: E402

DEMO_SEED_BASE = 500_000_000  # used by no benchmark, see PARTITIONS in frs.heldout
CHOICES = {"size": ("small", "medium"), "flexibility": ("low", "high"), "outage": ("short", "long"), "due": ("standard", "tight")}
SOLVE_LIMIT_S = 2.0
_one_at_a_time = threading.Lock()


class BadRequest(ValueError):
    pass


def parse(query: str) -> dict:
    """Checked settings from the query string."""
    given = parse_qs(query, keep_blank_values=True)
    unknown = set(given) - set(CHOICES) - {"number"}
    if unknown:
        raise BadRequest("Unknown setting: " + ", ".join(sorted(unknown))[:80])
    out = {}
    for name, allowed in CHOICES.items():
        value = given.get(name, [allowed[0]])[-1]
        if value not in allowed:
            raise BadRequest(f"{name} must be one of: {', '.join(allowed)}.")
        out[name] = value
    number = given.get("number", ["1"])[-1]
    if not (number.isascii() and number.isdigit() and 1 <= int(number[:6]) <= 9999 and len(number) <= 4):
        raise BadRequest("The scenario number must be a whole number from 1 to 9999.")
    return {**out, "number": int(number)}


def solve(settings: dict) -> dict:
    from frs.generator import make_scenario
    from frs.model import Instance
    from frs.pipeline import reschedule

    name = f"demo_{settings['number']}"
    sc = make_scenario(settings["size"], settings["flexibility"], settings["outage"], DEMO_SEED_BASE + settings["number"], name, due_profile=settings["due"])
    result = reschedule(Instance.from_dict(sc["instance"]), sc["original"], sc["outage"], time_limit=SOLVE_LIMIT_S)
    out = compact(sc, result)
    out["gain"] = (out["methods"][out["best"]]["T"] - out["methods"]["final"]["T"]) / len(out["jobs"])
    return out


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (name fixed by the base class)
        port = self.server.server_address[1]
        hosts = {f"{name}{end}" for name in ("127.0.0.1", "localhost") for end in (f":{port}", *([""] if port == 80 else []))}
        if self.headers.get("Host") not in hosts or self.headers.get("Sec-Fetch-Site") not in (None, "none", "same-origin"):
            # another website, or a foreign host name that points to this computer
            if self.path.startswith("/api/") or self.headers.get("Host") not in hosts:
                return self.reply(403, {"error": f"Open the demo at http://127.0.0.1:{port}"})
        url = urlsplit(self.path)
        if url.path == "/api/solve":
            return self.answer(url.query)
        if url.path == "/api/ready":
            return self.reply(200, {"ready": True})
        return super().do_GET()

    def answer(self, query: str) -> None:
        try:
            settings = parse(query)
        except BadRequest as e:
            return self.reply(400, {"error": str(e)})
        if not _one_at_a_time.acquire(blocking=False):
            return self.reply(429, {"error": "Another scenario is being solved. Try again in a few seconds."})
        try:
            status, body = 200, solve(settings)
        except Exception as e:  # the page must get an answer; the details go to the console
            self.log_error("solve failed: %r", e)
            status, body = 500, {"error": "This scenario could not be solved. Details are in the server window."}
        finally:
            _one_at_a_time.release()  # before the answer, so that the next request is never refused by mistake
        return self.reply(status, body)

    def reply(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:")
        super().end_headers()


def make_server(port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=str(HERE / "static")))


def main() -> int:
    ap = argparse.ArgumentParser(description="Local demo of the factory rescheduling system")
    ap.add_argument("--port", type=int, default=8000)
    port = ap.parse_args().port
    try:
        server = make_server(port)
    except OSError as e:
        print(f"Port {port} cannot be used ({e.strerror}). Try: python demo/server.py --port {port + 1}")
        return 1
    print(f"Open http://127.0.0.1:{port}   (Ctrl+C stops the demo)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
