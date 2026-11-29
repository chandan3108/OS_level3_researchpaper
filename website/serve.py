import argparse
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from m4study.model import demo_case

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "website"
FILES = {
    "/": WEB / "index.html",
    "/index.html": WEB / "index.html",
    "/assets/app.css": WEB / "assets" / "app.css",
    "/assets/app.js": WEB / "assets" / "app.js",
    "/assets/study-data.js": WEB / "assets" / "study-data.js",
}
for name in (
    "report_ieee/OS_Project_IEEE_Report_Apple_M4.pdf",
    "presentation/OS_Research_Presentation.pptx",
    "literature_review/Energy_Aware_Scheduling_Review.pdf",
    "m4study/scheduler.py",
    "m4study/source_data.json",
    "results/m4/native_trials.csv",
    "results/m4/raw/native.jsonl.gz",
    "results/m4/raw/power_samples.csv.gz",
):
    FILES["/" + name] = ROOT / name


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, data, kind):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", len(data))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json(self, status, data):
        self.respond(status, json.dumps(data, allow_nan=False).encode(), "application/json")

    def do_GET(self):
        host = self.headers.get("Host", "").partition(":")[0]
        if host not in {"localhost", "127.0.0.1"}:
            self.json(403, {"error": "Only requests from the local address are accepted."})
            return
        parsed = urlsplit(self.path)
        if parsed.path == "/api/simulate":
            try:
                values = parse_qs(parsed.query, max_num_fields=4)
                args = [values[key][0] for key in ("profile", "scenario", "seed", "cost")]
                result = demo_case(args[0], args[1], int(args[2]), args[3])
            except (KeyError, ValueError):
                self.json(400, {"error": "Choose a valid profile, error scenario, seed and cost."})
                return
            self.json(200, result)
            return
        path = FILES.get(parsed.path)
        if path is None or not path.is_file():
            self.json(404, {"error": "File not found."})
            return
        kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".gz":
            kind = "application/gzip"
        self.respond(200, path.read_bytes(), kind)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8841)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        print(f"Cadence M4 demo: http://127.0.0.1:{args.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
