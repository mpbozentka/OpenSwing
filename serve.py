#!/usr/bin/env python3
"""Serve OpenSwing locally for the viewer.

    python3 serve.py            # http://127.0.0.1:8765/viewer/
    python3 serve.py --port 9000

Serves the project root (so the viewer can read out/ and clips/) on
127.0.0.1 only, with HTTP Range support so <video> can seek. Standard
library only; works on Python 3.9.
"""
import argparse
import json
import subprocess
import threading
import email.utils
import os
import posixpath
import re
import shutil
import sys
import time
import urllib.parse
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.abspath(__file__))
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
# Only these top folders are served as files. Everything else (.git, library.json, answer_key, lab code) stays private.
SERVED_DIRS = ("viewer", "out", "clips", "markers")
# Requests must be addressed to this computer by name, which blocks "DNS rebinding" from other websites.
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


class LabHandler(SimpleHTTPRequestHandler):
    extensions_map = dict(SimpleHTTPRequestHandler.extensions_map)
    extensions_map.update({
        ".js": "text/javascript",
        ".mjs": "text/javascript",
        ".json": "application/json",
        ".mp4": "video/mp4",
        ".m4v": "video/mp4",
        ".mov": "video/quicktime",
        ".webm": "video/webm",
    })

    _range = None  # (start, length) while answering a Range request

    def end_headers(self):
        self.send_header("Accept-Ranges", "bytes")
        # The lab regenerates result.json while the viewer is open.
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _host_ok(self):
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):
            host = host.split("]", 1)[0] + "]"
        else:
            host = host.split(":", 1)[0]
        if host in ALLOWED_HOSTS:
            return True
        self._json(403, {"error": "This server only answers on this computer (open http://127.0.0.1:8765/)"})
        return False

    def send_head(self):
        self._range = None
        bare = self.path.split("?", 1)[0].split("#", 1)[0]
        clean = posixpath.normpath("/" + urllib.parse.unquote(bare).replace("\\", "/"))   # resolve any ".." first
        top = clean.lstrip("/").split("/", 1)[0]
        if bare not in ("", "/") and top not in SERVED_DIRS:
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return None
        if bare in ("", "/"):
            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", "/viewer/" + ("?" + self.path.split("?", 1)[1] if "?" in self.path else ""))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None

        header = self.headers.get("Range")
        path = self.translate_path(self.path)
        if not header or os.path.isdir(path):
            return super().send_head()

        match = RANGE_RE.match(header.strip())
        if not match or not os.path.isfile(path):
            return super().send_head()

        try:
            f = open(path, "rb")
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return None

        size = os.fstat(f.fileno()).st_size
        first, last = match.groups()
        if first == "" and last == "":
            f.close()
            return super().send_head()
        if first == "":  # suffix range: last N bytes
            length = min(int(last), size)
            start, end = size - length, size - 1
        else:
            start = int(first)
            end = int(last) if last else size - 1
            end = min(end, size - 1)

        if start >= size or start > end:
            f.close()
            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            self.send_header("Content-Range", "bytes */%d" % size)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None

        length = end - start + 1
        f.seek(start)
        self._range = (start, length)
        self.send_response(HTTPStatus.PARTIAL_CONTENT)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Content-Length", str(length))
        mtime = os.fstat(f.fileno()).st_mtime
        self.send_header("Last-Modified", email.utils.formatdate(mtime, usegmt=True))
        self.end_headers()
        return f

    def copyfile(self, source, outputfile):
        if self._range is None:
            return shutil.copyfileobj(source, outputfile)
        remaining = self._range[1]
        while remaining > 0:
            chunk = source.read(min(64 * 1024, remaining))
            if not chunk:
                break
            outputfile.write(chunk)
            remaining -= len(chunk)

    def handle_one_request(self):
        # Browsers drop video connections mid-transfer whenever they seek.
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    # ---- saving a P position from the viewer ----
    _save_lock = threading.Lock()

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # ---- adding a swing from the viewer ----
    jobs = {}   # clip -> {"state": "running|done|failed", "step": "...", "n": 2, "of": 7, "error": ""}

    def _allowed(self):
        # only pages served by this viewer may save
        origin = self.headers.get("Origin") or ""
        return not origin or re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?$", origin)

    def do_HEAD(self):
        if not self._host_ok():
            return
        return super().do_HEAD()

    def do_GET(self):
        if not self._host_ok():
            return
        bare, _, query = self.path.partition("?")
        if bare == "/api/swings":
            out = []
            meta = self._lib_meta()
            mdir = os.path.join(ROOT, "markers")
            for name in sorted(os.listdir(mdir)):
                if not name.endswith(".json"):
                    continue
                clip = name[:-5]
                try:
                    with open(os.path.join(mdir, name)) as f:
                        cfg = json.load(f)
                except Exception:
                    continue
                job = LabHandler.jobs.get(clip)
                ready = os.path.isfile(os.path.join(ROOT, "out", clip, "swing.json")) and not (job and job["state"] == "running")
                title = cfg.get("title", clip)
                m = meta.get(clip, {})
                parts = [x.strip() for x in title.split("\u00b7")]
                thumb = "clips/%s/face-on.mp4" % clip
                out.append({"clip": clip, "title": title, "ready": ready, "views": sorted(cfg.get("views", {})), "job": job,
                            "person": m.get("person") or parts[0], "name": m.get("name") or " \u00b7 ".join(parts[1:]) or title,
                            "kind": m.get("kind") or ("model" if clip.startswith("rory") else "student"),
                            "added": m.get("added", ""), "height_in": cfg.get("height_in"), "left": cfg.get("handed") == "left",
                            "note": cfg.get("capture_note", ""), "checked": "not yet checked" not in str(cfg.get("markers_source", "")) and "rough guesses" not in str(cfg.get("markers_source", "")),
                            "thumb": thumb if os.path.isfile(os.path.join(ROOT, thumb)) else ""})
            for clip, job in LabHandler.jobs.items():      # a swing still being tracked has no markers file yet
                if not any(o["clip"] == clip for o in out):
                    m = meta.get(clip, {})
                    out.append({"clip": clip, "title": job.get("title", clip), "ready": False, "views": [], "job": job, "person": m.get("person") or job.get("title", clip),
                                "name": m.get("name") or "", "kind": m.get("kind", "student"), "added": m.get("added", ""), "thumb": ""})
            return self._json(200, {"swings": out})
        if bare == "/api/job":
            clip = urllib.parse.parse_qs(query).get("clip", [""])[0]
            return self._json(200, LabHandler.jobs.get(clip) or {"state": "none"})
        return super().do_GET()

    def do_PUT(self):
        """Receive one video for a new swing: PUT /api/upload?clip=<id>&view=face-on|down-the-line&name=<file name>"""
        if not self._host_ok():
            return
        bare, _, query = self.path.partition("?")
        if bare != "/api/upload":
            return self._json(404, {"error": "unknown address"})
        if not self._allowed():
            return self._json(403, {"error": "not allowed from this page"})
        q = urllib.parse.parse_qs(query)
        clip, view, name = q.get("clip", [""])[0], q.get("view", [""])[0], q.get("name", ["video.mp4"])[0]
        ext = os.path.splitext(name)[1].lower()
        n = int(self.headers.get("Content-Length") or 0)
        if not re.match(r"^[a-z0-9][a-z0-9-]{0,60}$", clip) or view not in ("face-on", "down-the-line") or ext not in (".mp4", ".mov", ".m4v", ".webm"):
            return self._json(400, {"error": "Needs a swing id, a view, and an mp4 or mov video"})
        if n <= 0 or n > 4 * 1024 ** 3:
            return self._json(400, {"error": "The video is empty or larger than 4 GB"})
        folder = os.path.join(ROOT, "clips", "_src")
        os.makedirs(folder, exist_ok=True)
        dest = os.path.join(folder, "%s-%s%s" % (clip, view, ext))
        left = n
        with open(dest + ".part", "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(1024 * 1024, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left:
            os.remove(dest + ".part")
            return self._json(400, {"error": "The upload stopped part way"})
        os.replace(dest + ".part", dest)
        return self._json(200, {"ok": True, "file": os.path.relpath(dest, ROOT)})

    @staticmethod
    def _uv():
        return next((c for c in [os.path.expanduser("~/.local/bin/uv"), "/opt/homebrew/bin/uv", "/usr/local/bin/uv"] if os.path.isfile(c)), "uv")

    @staticmethod
    def _run_job(clip, steps):
        job = LabHandler.jobs[clip]
        env = dict(os.environ, PATH=os.path.expanduser("~/.local/bin") + ":/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", ""))
        log = os.path.join(ROOT, "out", clip, "add.log")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        for i, (label, cmd, must) in enumerate(steps):
            job.update(step=label, n=i + 1, of=len(steps), since=time.time())
            with open(log, "a") as lf:
                lf.write("\n== %s\n" % label)
                lf.flush()
                r = subprocess.run([LabHandler._uv(), "run", "python"] + cmd, cwd=ROOT, env=env, stdout=lf, stderr=subprocess.STDOUT)
            if r.returncode != 0 and must:
                try:
                    tail = open(log).read()[-400:]
                except OSError:
                    tail = ""
                job.update(state="failed", error="Stopped at: %s. %s" % (label, tail.strip().splitlines()[-1] if tail.strip() else ""))
                return
        job.update(state="done", step="Ready", open="?swing=out/%s/swing.json" % clip)

    @staticmethod
    def _lib_meta():
        try:
            with open(os.path.join(ROOT, "library.json")) as f:
                return json.load(f)
        except Exception:
            return {}

    def _add_swing(self, req):
        title = re.sub(r"\s+", " ", str(req.get("title", ""))).strip()[:80]
        clip = str(req.get("clip", ""))
        if not title or not re.match(r"^[a-z0-9][a-z0-9-]{0,60}$", clip):
            return self._json(400, {"error": "Give the swing a name"})
        if os.path.isfile(os.path.join(ROOT, "markers", clip + ".json")) or (LabHandler.jobs.get(clip) or {}).get("state") == "running":
            return self._json(409, {"error": "There is already a swing with that name. Change the name a little."})
        os.makedirs(os.path.join(ROOT, "clips", "_src"), exist_ok=True)
        # one video is enough (the 3D avatar is then shown from that side only); two give every measurement
        views = [v for v in ("face-on", "down-the-line") if req.get("has", {}).get(v, True)]
        if not views:
            return self._json(400, {"error": "Pick at least one video"})
        src = {}
        for view in views:
            hit = [f for f in os.listdir(os.path.join(ROOT, "clips", "_src")) if f.startswith("%s-%s." % (clip, view))]
            if not hit:
                return self._json(400, {"error": "The %s video did not arrive" % view.replace("-", " ")})
            src[view] = os.path.join("clips", "_src", hit[0])
        height = float(req.get("height_in") or 70)
        club_in = {"driver": 45, "wood": 42, "iron": 37, "wedge": 35.5}.get(str(req.get("club", "iron")), 37)
        m = "markers/%s.json" % clip
        steps = []
        for view in views:
            cmd = ["lab/add_swing.py", src[view], "--id", clip, "--view", view, "--title", title, "--height", str(height)]
            if req.get("left"):
                cmd.append("--left")
            steps.append(("Finding the body in the %s video (the slow part, a few minutes)" % view.replace("-", " "), cmd, True))
        for view in views:
            steps.append(("Finding the club, %s" % view.replace("-", " "), ["lab/club.py", clip, view, "--club-in", str(club_in)], False))
        steps += [("Taking out camera movement, using the ball", ["lab/stabilize.py", m], False),
                  ("Measuring", ["lab/measure.py", m], True),
                  ("Building the 3D avatar", ["lab/fuse3d.py", m], False)]
        with LabHandler._save_lock:
            meta = self._lib_meta()
            meta[clip] = {"person": re.sub(r"\s+", " ", str(req.get("person", ""))).strip()[:60], "kind": "model" if req.get("kind") == "model" else "student",
                          "name": re.sub(r"\s+", " ", str(req.get("name", ""))).strip()[:60], "club": str(req.get("club", "iron"))[:12],
                          "added": time.strftime("%Y-%m-%d"), "height_in": height, "left": bool(req.get("left"))}
            with open(os.path.join(ROOT, "library.json"), "w") as f:
                json.dump(meta, f, indent=1)
        LabHandler.jobs[clip] = {"state": "running", "title": title, "step": "Starting", "n": 0, "of": len(steps), "started": time.time()}
        threading.Thread(target=LabHandler._run_job, args=(clip, steps), daemon=True).start()
        return self._json(200, {"ok": True, "clip": clip})

    def do_POST(self):
        if not self._host_ok():
            return
        if self.path == "/api/add-swing":
            if not self._allowed():
                return self._json(403, {"error": "not allowed from this page"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(n)) if 0 < n <= 4096 else {}
            except Exception as e:
                return self._json(400, {"error": "bad request: %s" % e})
            return self._add_swing(req)
        if self.path != "/api/marker":
            return self._json(404, {"error": "unknown address"})
        if not self._allowed():
            return self._json(403, {"error": "not allowed from this page"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 4096:
                raise ValueError("bad size")
            req = json.loads(self.rfile.read(n))
            clip, view, pos, frame = str(req["clip"]), str(req["view"]), str(req["p"]), int(req["frame"])
            if not re.match(r"^[a-z0-9][a-z0-9-]*$", clip):
                raise ValueError("bad clip name")
        except Exception as e:
            return self._json(400, {"error": "bad request: %s" % e})
        mfile = os.path.join(ROOT, "markers", clip + ".json")
        if not os.path.isfile(mfile):
            return self._json(404, {"error": "no markers file for this clip"})
        with LabHandler._save_lock:
            with open(mfile) as f:
                cfg = json.load(f)
            if view not in cfg["views"] or pos not in cfg["views"][view]["positions"]:
                return self._json(400, {"error": "unknown view or position"})
            P = cfg["views"][view]["positions"]
            order = ["P%d" % i for i in range(1, 11)]
            i = order.index(pos)
            lo = P[order[i - 1]] if i > 0 else -1
            hi = P[order[i + 1]] if i < 9 else 10 ** 9
            if not (lo < frame < hi):
                return self._json(409, {"error": "%s has to sit between %s and %s. Move the neighbour first." % (
                    pos, order[i - 1] if i > 0 else "the start", order[i + 1] if i < 9 else "the end")})
            old = P[pos]
            P[pos] = frame
            cfg["markers_source"] = "markers set in the Lab viewer"
            cfg.setdefault("marker_notes", {})["%s %s" % (view, pos)] = "set in the viewer, was frame %d" % (old + 1)
            tmp = mfile + ".tmp"
            with open(tmp, "w") as f:
                json.dump(cfg, f, indent=1)
            os.replace(tmp, mfile)
            uv = next((c for c in [os.path.expanduser("~/.local/bin/uv"), "/opt/homebrew/bin/uv", "/usr/local/bin/uv"]
                       if os.path.isfile(c)), "uv")
            try:
                subprocess.run([uv, "run", "python", "lab/measure.py", "markers/%s.json" % clip], cwd=ROOT,
                               check=True, capture_output=True, timeout=120)
                key = os.path.join("answer_key", "rory-gears-2019.json")
                if clip == "rory-sim" and os.path.isfile(os.path.join(ROOT, key)):
                    subprocess.run([uv, "run", "python", "lab/score.py", clip, key, "--no-history"], cwd=ROOT,
                                   check=True, capture_output=True, timeout=120)
            except Exception as e:
                detail = getattr(e, "stderr", b"") or b""
                return self._json(500, {"error": "saved the marker, but the numbers did not update: %s %s" % (e, detail[-300:].decode("utf8", "replace"))})
        return self._json(200, {"ok": True, "p": pos, "frame": frame, "was": old})

    def log_message(self, fmt, *args):
        if os.environ.get("LAB_QUIET"):
            return
        super().log_message(fmt, *args)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("Warning: serving on %s lets other computers on the network open the Lab. It has no password." % args.host, flush=True)
        ALLOWED_HOSTS.add(args.host.lower())
    handler = partial(LabHandler, directory=ROOT)
    server = ThreadingHTTPServer((args.host, args.port), handler)
    server.daemon_threads = True
    print("OpenSwing: http://%s:%d/viewer/" % (args.host, args.port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
