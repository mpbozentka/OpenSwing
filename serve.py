#!/usr/bin/env python3
"""Serve OpenSwing locally for the viewer.

    python3 serve.py            # http://127.0.0.1:8765/viewer/
    python3 serve.py --port 9000

Serves the project root (so the viewer can read out/ and clips/) on
127.0.0.1 only, with HTTP Range support so <video> can seek. Standard
library only; works on Python 3.9+.
"""
import argparse
import email.utils
import json
import math
import os
import posixpath
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.abspath(__file__))
REAL_ROOT = os.path.realpath(ROOT)
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
CLIP_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")
PROGRESS_RE = re.compile(r"PROGRESS\s+(\d+)\s*/\s*(\d+)")
# Only these top folders are served as files. Everything else (.git, library.json, answer_key, lab code) stays private.
SERVED_DIRS = ("viewer", "out", "clips", "markers")
# Requests must be addressed to this computer by name, which blocks "DNS rebinding" from other websites.
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
BUILTIN_CLIPS = ("rory-sim", "rory-iron")
VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".webm")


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
    _save_lock = threading.Lock()     # protects LabHandler.jobs, library.json, and worker startup
    _measure_lock = threading.Lock()  # serializes marker/swing mutations and re-measurement runs
    _job_queue = queue.Queue()
    _worker_started = False
    jobs = {}  # clip -> {"state": "queued|running|done|failed", "step": "...", "n": 2, "of": 7, "progress": 0..100, "error": ""}

    def send_response(self, code, message=None):
        self._status_code = code
        self._cache_control_sent = False
        super().send_response(code, message)

    def _cache_control(self):
        if getattr(self, "_status_code", 200) >= 400:
            return "no-store"
        bare = (self.path or "").split("?", 1)[0].split("#", 1)[0]
        clean = posixpath.normpath("/" + urllib.parse.unquote(bare).replace("\\", "/").lstrip("/"))
        ext = os.path.splitext(clean)[1].lower()
        if clean.startswith("/api/") or ext == ".json":
            return "no-store"
        if clean.startswith("/viewer/vendor/") or ext in VIDEO_EXTS:
            return "public, max-age=86400"
        if ext in (".html", ".js", ".mjs", ".css") or bare.endswith("/") or clean == "/viewer":
            return "no-cache"
        return "no-cache"

    def end_headers(self):
        self.send_header("Accept-Ranges", "bytes")
        if not getattr(self, "_cache_control_sent", False):
            self.send_header("Cache-Control", self._cache_control())
            self._cache_control_sent = True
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
        clean = posixpath.normpath("/" + urllib.parse.unquote(bare).replace("\\", "/").lstrip("/"))   # resolve any ".." first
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

        path = self.translate_path(self.path)
        real_path = os.path.realpath(path)
        if real_path != REAL_ROOT and not real_path.startswith(REAL_ROOT + os.sep):
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return None
        if real_path != REAL_ROOT:
            real_top = os.path.relpath(real_path, REAL_ROOT).split(os.sep, 1)[0]
            if real_top not in SERVED_DIRS:
                self.send_error(HTTPStatus.NOT_FOUND, "File not found")
                return None

        header = self.headers.get("Range")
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

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cache_control_sent = True
        self.end_headers()
        self.wfile.write(body)

    def _allowed(self):
        # only pages served by this viewer may save
        origin = self.headers.get("Origin") or ""
        return not origin or bool(re.match(r"^http://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", origin))

    def _read_json_body(self, max_bytes=4096):
        raw_len = self.headers.get("Content-Length") or "0"
        try:
            n = int(raw_len)
        except ValueError:
            raise ValueError("Invalid Content-Length header")
        if n <= 0 or n > max_bytes:
            raise ValueError("Request body is empty or too large")
        obj = json.loads(self.rfile.read(n))
        if not isinstance(obj, dict):
            raise ValueError("Expected a JSON object")
        return obj

    @staticmethod
    def _write_json_atomic(path, obj):
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(obj, f, indent=1)
        os.replace(tmp, path)

    @staticmethod
    def _parse_height(val, default=None):
        if val is None or val == "":
            if default is not None:
                return default
            raise ValueError("Height must be a number between 24 and 96 inches.")
        if isinstance(val, bool):
            raise ValueError("Height must be a number between 24 and 96 inches.")
        try:
            h = float(val)
        except (TypeError, ValueError):
            raise ValueError("Height must be a number between 24 and 96 inches.")
        if not math.isfinite(h) or h < 24 or h > 96:
            raise ValueError("Height must be between 24 and 96 inches.")
        return int(h) if h.is_integer() else h

    @staticmethod
    def _uv():
        return next((c for c in [os.path.expanduser("~/.local/bin/uv"), "/opt/homebrew/bin/uv", "/usr/local/bin/uv"] if os.path.isfile(c)), "uv")

    @staticmethod
    def _sub_env():
        return dict(
            os.environ,
            PATH=os.path.expanduser("~/.local/bin") + ":/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", ""),
            PYTHONUNBUFFERED="1",
        )

    @staticmethod
    def _lib_meta():
        try:
            with open(os.path.join(ROOT, "library.json")) as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _job_path(clip):
        return os.path.join(ROOT, "out", clip, "job.json")

    @classmethod
    def _persist_job_locked(cls, clip):
        job = cls.jobs.get(clip)
        if not job:
            return
        try:
            cls._write_json_atomic(cls._job_path(clip), job)
        except OSError:
            pass

    @classmethod
    def _update_job(cls, clip, persist=True, **fields):
        with cls._save_lock:
            job = cls.jobs.get(clip)
            if job is None:
                job = {"clip": clip}
                cls.jobs[clip] = job
            job.update(fields)
            job["updated"] = time.time()
            if persist:
                cls._persist_job_locked(clip)

    @classmethod
    def _load_persisted_jobs(cls):
        out_dir = os.path.join(ROOT, "out")
        if not os.path.isdir(out_dir):
            return
        now = time.time()
        max_age = 7 * 86400
        for clip in sorted(os.listdir(out_dir)):
            if not CLIP_RE.match(clip):
                continue
            jpath = os.path.join(out_dir, clip, "job.json")
            if not os.path.isfile(jpath):
                continue
            try:
                with open(jpath) as f:
                    job = json.load(f)
            except Exception:
                continue
            if not isinstance(job, dict):
                continue
            state = job.get("state")
            if state in ("running", "queued"):
                job["state"] = "failed"
                job["step"] = "Stopped"
                job["error"] = "Stopped when the server restarted"
                job["updated"] = now
                with cls._save_lock:
                    cls.jobs[clip] = job
                    cls._persist_job_locked(clip)
            elif state == "failed":
                ts = job.get("updated") or job.get("started")
                if ts is None or (isinstance(ts, (int, float)) and (now - ts) <= max_age):
                    with cls._save_lock:
                        cls.jobs[clip] = job

    @classmethod
    def _ensure_worker_locked(cls):
        if not cls._worker_started:
            cls._worker_started = True
            threading.Thread(target=cls._worker_loop, name="openswing-worker", daemon=True).start()

    @classmethod
    def _worker_loop(cls):
        while True:
            clip, steps = cls._job_queue.get()
            try:
                cls._run_job(clip, steps)
            except Exception as e:
                cls._update_job(clip, state="failed", error="Unexpected error: %s" % e)
            finally:
                cls._job_queue.task_done()

    @staticmethod
    def _cleanup_src(clip):
        src_dir = os.path.join(ROOT, "clips", "_src")
        if not os.path.isdir(src_dir):
            return
        prefixes = ("%s-face-on." % clip, "%s-down-the-line." % clip)
        for fname in os.listdir(src_dir):
            if fname.startswith(prefixes):
                try:
                    os.remove(os.path.join(src_dir, fname))
                except OSError:
                    pass

    @classmethod
    def _run_job(cls, clip, steps):
        env = cls._sub_env()
        uv = cls._uv()
        log = os.path.join(ROOT, "out", clip, "add.log")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        try:
            for i, (label, cmd, must) in enumerate(steps):
                cls._update_job(clip, state="running", step=label, n=i + 1, of=len(steps), progress=0, since=time.time())
                with open(log, "a") as lf:
                    lf.write("\n== %s\n" % label)
                    lf.flush()
                    proc = subprocess.Popen(
                        [uv, "run", "python"] + cmd,
                        cwd=ROOT,
                        env=env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        bufsize=1,
                    )
                    last_pct = -1
                    last_persist = 0.0
                    if proc.stdout is not None:
                        for line in proc.stdout:
                            lf.write(line)
                            lf.flush()
                            m = PROGRESS_RE.search(line)
                            if m:
                                cur, tot = int(m.group(1)), int(m.group(2))
                                if tot > 0:
                                    pct = max(0, min(100, int(round(100.0 * cur / tot))))
                                    if pct != last_pct:
                                        last_pct = pct
                                        now = time.time()
                                        should_persist = (pct == 100) or (now - last_persist >= 1.0)
                                        if should_persist:
                                            last_persist = now
                                        cls._update_job(clip, persist=should_persist, progress=pct)
                    rc = proc.wait()
                if rc != 0 and must:
                    try:
                        tail = open(log).read()[-400:]
                    except OSError:
                        tail = ""
                    lines = [ln for ln in tail.strip().splitlines() if ln.strip()]
                    cls._update_job(
                        clip,
                        state="failed",
                        error="Stopped at: %s. %s" % (label, lines[-1] if lines else ""),
                    )
                    return
            cls._update_job(
                clip,
                state="done",
                step="Ready",
                progress=100,
                error="",
                open="?swing=out/%s/swing.json" % clip,
            )
        finally:
            cls._cleanup_src(clip)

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
            with LabHandler._save_lock:
                jobs_snap = {k: dict(v) for k, v in LabHandler.jobs.items()}
                meta = self._lib_meta()
            mdir = os.path.join(ROOT, "markers")
            if os.path.isdir(mdir):
                for name in sorted(os.listdir(mdir)):
                    if not name.endswith(".json"):
                        continue
                    clip = name[:-5]
                    try:
                        with open(os.path.join(mdir, name)) as f:
                            cfg = json.load(f)
                    except Exception:
                        continue
                    job = jobs_snap.get(clip)
                    active = bool(job and job.get("state") in ("running", "queued"))
                    ready = os.path.isfile(os.path.join(ROOT, "out", clip, "swing.json")) and not active
                    title = cfg.get("title", clip)
                    m = meta.get(clip, {})
                    parts = [x.strip() for x in title.split("\u00b7")]
                    views_dict = cfg.get("views", {}) if isinstance(cfg.get("views"), dict) else {}
                    thumb = ""
                    for v in ("face-on", "down-the-line"):
                        cand = "clips/%s/%s.mp4" % (clip, v)
                        if os.path.isfile(os.path.join(ROOT, cand)):
                            thumb = cand
                            break
                    has_raw = any(
                        os.path.isfile(os.path.join(ROOT, "out", clip, v, "points.npz"))
                        for v in views_dict
                    )
                    out.append({
                        "clip": clip,
                        "title": title,
                        "ready": ready,
                        "views": sorted(views_dict),
                        "job": job,
                        "person": m.get("person") or parts[0],
                        "name": m.get("name") or " \u00b7 ".join(parts[1:]) or title,
                        "kind": m.get("kind") or ("model" if clip.startswith("rory") else "student"),
                        "club": m.get("club", ""),
                        "added": m.get("added", ""),
                        "height_in": cfg.get("height_in"),
                        "left": cfg.get("handed") == "left",
                        "note": cfg.get("capture_note", ""),
                        "checked": "not yet checked" not in str(cfg.get("markers_source", "")) and "rough guesses" not in str(cfg.get("markers_source", "")),
                        "has_raw": has_raw,
                        "can_delete": clip not in BUILTIN_CLIPS,
                        "thumb": thumb,
                    })
            for clip, job in jobs_snap.items():  # a swing still being tracked has no markers file yet
                if not any(o["clip"] == clip for o in out):
                    m = meta.get(clip, {})
                    out.append({
                        "clip": clip,
                        "title": job.get("title", clip),
                        "ready": False,
                        "views": [],
                        "job": job,
                        "person": m.get("person") or job.get("title", clip),
                        "name": m.get("name") or "",
                        "kind": m.get("kind", "student"),
                        "club": m.get("club", ""),
                        "added": m.get("added", ""),
                        "height_in": m.get("height_in"),
                        "left": bool(m.get("left")),
                        "note": "",
                        "checked": False,
                        "has_raw": False,
                        "can_delete": clip not in BUILTIN_CLIPS,
                        "thumb": "",
                    })
            return self._json(200, {"swings": out})
        if bare == "/api/job":
            clip = urllib.parse.parse_qs(query).get("clip", [""])[0]
            with LabHandler._save_lock:
                job = dict(LabHandler.jobs[clip]) if clip in LabHandler.jobs else {"state": "none"}
            return self._json(200, job)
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
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json(400, {"error": "Invalid Content-Length header"})
        if not CLIP_RE.match(clip) or view not in ("face-on", "down-the-line") or ext not in VIDEO_EXTS:
            return self._json(400, {"error": "Needs a swing id, a view, and an mp4 or mov video"})
        if n <= 0 or n > 4 * 1024 ** 3:
            return self._json(400, {"error": "The video is empty or larger than 4 GB"})
        with LabHandler._save_lock:
            active = (LabHandler.jobs.get(clip) or {}).get("state") in ("running", "queued")
        if os.path.isfile(os.path.join(ROOT, "markers", clip + ".json")) or active:
            return self._json(409, {"error": "There is already a swing with that name. Change the name a little."})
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
            try:
                os.remove(dest + ".part")
            except OSError:
                pass
            return self._json(400, {"error": "The upload stopped part way"})
        os.replace(dest + ".part", dest)
        return self._json(200, {"ok": True, "file": os.path.relpath(dest, ROOT)})

    def _add_swing(self, req):
        title = re.sub(r"\s+", " ", str(req.get("title", ""))).strip()[:80]
        clip = str(req.get("clip", ""))
        if not title or not CLIP_RE.match(clip):
            return self._json(400, {"error": "Give the swing a name"})
        try:
            height = self._parse_height(req.get("height_in"), default=70) if "height_in" in req else 70
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        with LabHandler._save_lock:
            active = (LabHandler.jobs.get(clip) or {}).get("state") in ("running", "queued")
        if os.path.isfile(os.path.join(ROOT, "markers", clip + ".json")) or active:
            return self._json(409, {"error": "There is already a swing with that name. Change the name a little."})
        src_folder = os.path.join(ROOT, "clips", "_src")
        os.makedirs(src_folder, exist_ok=True)
        # one video is enough (the 3D avatar is then shown from that side only); two give every measurement
        has_map = req.get("has") if isinstance(req.get("has"), dict) else {}
        views = [v for v in ("face-on", "down-the-line") if has_map.get(v, True)]
        if not views:
            return self._json(400, {"error": "Pick at least one video"})
        src = {}
        for view in views:
            hit = [f for f in os.listdir(src_folder) if f.startswith("%s-%s." % (clip, view))]
            if not hit:
                return self._json(400, {"error": "The %s video did not arrive" % view.replace("-", " ")})
            src[view] = os.path.join("clips", "_src", hit[0])
        club = str(req.get("club", "iron"))[:12]
        club_in = {"driver": 45, "wood": 42, "iron": 37, "wedge": 35.5}.get(club, 37)
        m = "markers/%s.json" % clip
        steps = []
        for view in views:
            cmd = ["lab/add_swing.py", src[view], "--id", clip, "--view", view, "--title", title, "--height", str(height)]
            if req.get("left"):
                cmd.append("--left")
            cmd.append("--skip-measure")
            steps.append(("Finding the body in the %s video (a few minutes)" % view.replace("-", " "), cmd, True))
        steps.append(("Steadying camera movement before finding the club", ["lab/stabilize.py", m, "--background-only"], False))
        for view in views:
            steps.append(("Finding the club, %s" % view.replace("-", " "), ["lab/club.py", clip, view, "--club-in", str(club_in)], False))
        steps.append(("Fine-tuning camera steadiness with the golf ball", ["lab/stabilize.py", m], False))
        steps.append(("Measuring", ["lab/measure.py", m], True))
        steps.append(("Building the 3D avatar", ["lab/fuse3d.py", m], False))

        with LabHandler._save_lock:
            if os.path.isfile(os.path.join(ROOT, "markers", clip + ".json")) or (LabHandler.jobs.get(clip) or {}).get("state") in ("running", "queued"):
                return self._json(409, {"error": "There is already a swing with that name. Change the name a little."})
            meta = self._lib_meta()
            meta[clip] = {
                "person": re.sub(r"\s+", " ", str(req.get("person", ""))).strip()[:60],
                "kind": "model" if req.get("kind") == "model" else "student",
                "name": re.sub(r"\s+", " ", str(req.get("name", ""))).strip()[:60],
                "club": club,
                "added": time.strftime("%Y-%m-%d"),
                "height_in": height,
                "left": bool(req.get("left")),
            }
            self._write_json_atomic(os.path.join(ROOT, "library.json"), meta)
            now = time.time()
            LabHandler.jobs[clip] = {
                "clip": clip,
                "state": "queued",
                "title": title,
                "step": "Waiting for current tracking job to finish",
                "n": 0,
                "of": len(steps),
                "progress": 0,
                "error": "",
                "started": now,
                "updated": now,
            }
            LabHandler._persist_job_locked(clip)
            LabHandler._ensure_worker_locked()
            LabHandler._job_queue.put((clip, steps))
        return self._json(200, {"ok": True, "clip": clip})

    def _delete_swing(self, req):
        clip = str(req.get("clip", ""))
        if not CLIP_RE.match(clip):
            return self._json(400, {"error": "Invalid swing id"})
        if clip in BUILTIN_CLIPS:
            return self._json(400, {"error": "Built-in sample swings cannot be archived."})
        with LabHandler._measure_lock:
            with LabHandler._save_lock:
                if (LabHandler.jobs.get(clip) or {}).get("state") in ("running", "queued"):
                    return self._json(409, {"error": "Wait for this swing to finish tracking before removing it."})
                meta = self._lib_meta()
                in_jobs = clip in LabHandler.jobs

            mfile = os.path.join(ROOT, "markers", clip + ".json")
            out_dir = os.path.join(ROOT, "out", clip)
            clip_dir = os.path.join(ROOT, "clips", clip)
            src_dir = os.path.join(ROOT, "clips", "_src")
            src_hits = []
            if os.path.isdir(src_dir):
                prefixes = ("%s-face-on." % clip, "%s-down-the-line." % clip)
                src_hits = [f for f in os.listdir(src_dir) if f.startswith(prefixes)]

            exists = (
                os.path.isfile(mfile)
                or os.path.isdir(out_dir)
                or os.path.isdir(clip_dir)
                or bool(src_hits)
                or clip in meta
                or in_jobs
            )
            if not exists:
                return self._json(404, {"error": "Swing not found."})

            date_str = time.strftime("%Y-%m-%d")
            ts = time.strftime("%H%M%S")
            archive_dir = os.path.join(ROOT, "_archive", date_str, "%s-%s" % (clip, ts))
            if os.path.exists(archive_dir):
                archive_dir = "%s-%03d" % (archive_dir, int(time.time() * 1000) % 1000)
            os.makedirs(archive_dir, exist_ok=True)

            moves = []
            if os.path.isfile(mfile):
                moves.append((mfile, os.path.join(archive_dir, "markers", clip + ".json")))
            if os.path.isdir(out_dir):
                moves.append((out_dir, os.path.join(archive_dir, "out", clip)))
            if os.path.isdir(clip_dir):
                moves.append((clip_dir, os.path.join(archive_dir, "clips", clip)))
            for fname in src_hits:
                moves.append((os.path.join(src_dir, fname), os.path.join(archive_dir, "clips", "_src", fname)))

            try:
                for src_path, dst_path in moves:
                    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
                    shutil.move(src_path, dst_path)
            except OSError as e:
                return self._json(500, {"error": "Could not archive all files for this swing: %s" % e})

            with LabHandler._save_lock:
                meta = self._lib_meta()
                if clip in meta:
                    del meta[clip]
                    self._write_json_atomic(os.path.join(ROOT, "library.json"), meta)
                LabHandler.jobs.pop(clip, None)

        return self._json(200, {"ok": True, "archived_to": os.path.relpath(archive_dir, ROOT)})

    def _update_swing(self, req):
        clip = str(req.get("clip", ""))
        if not CLIP_RE.match(clip):
            return self._json(400, {"error": "Invalid swing id"})
        person = re.sub(r"\s+", " ", str(req.get("person", ""))).strip()[:60]
        name = re.sub(r"\s+", " ", str(req.get("name", ""))).strip()[:60]
        if not person:
            return self._json(400, {"error": "Enter the golfer's name."})
        if not name:
            return self._json(400, {"error": "Enter a name for this swing."})
        kind = req.get("kind", "student")
        if kind not in ("student", "model"):
            return self._json(400, {"error": "Kind must be student or model."})
        has_height = "height_in" in req
        if has_height:
            try:
                req_height = self._parse_height(req["height_in"])
            except ValueError as e:
                return self._json(400, {"error": str(e)})
        else:
            req_height = None

        mfile = os.path.join(ROOT, "markers", clip + ".json")
        title = "%s \u00b7 %s" % (person, name)
        warnings = []

        with LabHandler._measure_lock:
            with LabHandler._save_lock:
                if (LabHandler.jobs.get(clip) or {}).get("state") in ("running", "queued"):
                    return self._json(409, {"error": "Wait for this swing to finish tracking before editing it."})
                meta = self._lib_meta()

            if not os.path.isfile(mfile) and clip not in meta:
                return self._json(404, {"error": "Swing not found."})

            cfg = None
            if os.path.isfile(mfile):
                try:
                    with open(mfile) as f:
                        cfg = json.load(f)
                except Exception as e:
                    return self._json(500, {"error": "Could not read markers file: %s" % e})

            prev = meta.get(clip, {})
            height = req_height if has_height else (cfg.get("height_in") if cfg and cfg.get("height_in") is not None else prev.get("height_in", 70))
            if not has_height:
                try:
                    height = self._parse_height(height, default=70)
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
            left = bool(req["left"]) if "left" in req else (cfg.get("handed") == "left" if cfg else bool(prev.get("left", False)))
            club = str(req.get("club", "") or "").strip()[:12] if "club" in req else prev.get("club", "iron")

            with LabHandler._save_lock:
                meta = self._lib_meta()
                prev = meta.get(clip, {})
                meta[clip] = {
                    "person": person,
                    "kind": kind,
                    "name": name,
                    "club": club,
                    "added": prev.get("added") or time.strftime("%Y-%m-%d"),
                    "height_in": height,
                    "left": left,
                }
                self._write_json_atomic(os.path.join(ROOT, "library.json"), meta)

            if cfg is not None:
                old_height = cfg.get("height_in")
                old_handed = cfg.get("handed")
                new_handed = "left" if left else "right"
                cfg["title"] = title
                cfg["height_in"] = height
                cfg["handed"] = new_handed
                self._write_json_atomic(mfile, cfg)

                changed_phys = (old_height != height) or (old_handed != new_handed)
                views_dict = cfg.get("views", {}) if isinstance(cfg.get("views"), dict) else {}
                has_raw = any(
                    os.path.isfile(os.path.join(ROOT, "out", clip, v, "points.npz"))
                    for v in views_dict
                )
                if changed_phys and has_raw:
                    uv = LabHandler._uv()
                    env = LabHandler._sub_env()
                    try:
                        subprocess.run(
                            [uv, "run", "python", "lab/measure.py", "markers/%s.json" % clip],
                            cwd=ROOT,
                            env=env,
                            check=True,
                            capture_output=True,
                            timeout=120,
                        )
                    except Exception as e:
                        detail = getattr(e, "stderr", b"") or b""
                        return self._json(500, {"error": "Saved the swing details, but the measurements did not update: %s %s" % (e, detail[-300:].decode("utf8", "replace"))})
                    try:
                        r3 = subprocess.run(
                            [uv, "run", "python", "lab/fuse3d.py", "markers/%s.json" % clip],
                            cwd=ROOT,
                            env=env,
                            check=False,
                            capture_output=True,
                            timeout=120,
                        )
                        if r3.returncode != 0:
                            msg = "3D avatar did not rebuild"
                            warnings.append(msg)
                            print("Warning (%s): %s" % (clip, msg), file=sys.stderr, flush=True)
                    except Exception as e:
                        msg = "3D avatar did not rebuild: %s" % e
                        warnings.append(msg)
                        print("Warning (%s): %s" % (clip, msg), file=sys.stderr, flush=True)

        resp = {"ok": True, "clip": clip, "title": title}
        if warnings:
            resp["warning"] = "; ".join(warnings)
        return self._json(200, resp)

    def _set_marker(self, req):
        try:
            clip = str(req["clip"])
            view = str(req["view"])
            pos = str(req["p"])
            raw_frame = req["frame"]
            if isinstance(raw_frame, bool) or not isinstance(raw_frame, (int, float)) or (isinstance(raw_frame, float) and not raw_frame.is_integer()):
                raise ValueError("bad frame")
            frame = int(raw_frame)
            if not CLIP_RE.match(clip):
                raise ValueError("bad clip name")
        except Exception as e:
            return self._json(400, {"error": "bad request: %s" % e})

        if frame < 0:
            return self._json(400, {"error": "Frame must be 0 or greater."})

        mfile = os.path.join(ROOT, "markers", clip + ".json")
        if not os.path.isfile(mfile):
            return self._json(404, {"error": "no markers file for this clip"})

        warnings = []
        with LabHandler._measure_lock:
            with LabHandler._save_lock:
                if (LabHandler.jobs.get(clip) or {}).get("state") in ("running", "queued"):
                    return self._json(409, {"error": "Wait for this swing to finish tracking before moving P positions."})

            with open(mfile) as f:
                cfg = json.load(f)
            if view not in cfg.get("views", {}) or pos not in cfg["views"][view].get("positions", {}):
                return self._json(400, {"error": "unknown view or position"})

            npz_path = os.path.join(ROOT, "out", clip, view, "points.npz")
            if not os.path.isfile(npz_path):
                return self._json(
                    400,
                    {"error": "Cannot move P positions on this built-in sample because its raw tracking data is not on disk. Add your own video to adjust P positions."},
                )

            result_path = os.path.join(ROOT, "out", clip, view, "result.json")
            if os.path.isfile(result_path):
                try:
                    with open(result_path) as rf:
                        res_data = json.load(rf)
                    total_frames = None
                    if isinstance(res_data.get("clip"), dict):
                        total_frames = res_data["clip"].get("frames")
                    if not isinstance(total_frames, int) or total_frames <= 0:
                        pts = res_data.get("points")
                        if isinstance(pts, dict) and isinstance(pts.get("xy"), list):
                            total_frames = len(pts["xy"])
                    if isinstance(total_frames, int) and total_frames > 0 and frame >= total_frames:
                        return self._json(400, {"error": "Frame %d is past the end of the video (%d frames)." % (frame, total_frames)})
                except Exception:
                    pass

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
            cfg["markers_source"] = "markers set in the OpenSwing viewer"
            cfg.setdefault("marker_notes", {})["%s %s" % (view, pos)] = "set in the viewer, was frame %d" % (old + 1)
            self._write_json_atomic(mfile, cfg)

            uv = LabHandler._uv()
            env = LabHandler._sub_env()
            marker_arg = "markers/%s.json" % clip

            if pos in ("P1", "P7") and os.path.isfile(os.path.join(ROOT, "clips", clip, view + ".mp4")):
                try:
                    rs = subprocess.run(
                        [uv, "run", "python", "lab/stabilize.py", marker_arg],
                        cwd=ROOT,
                        env=env,
                        check=False,
                        capture_output=True,
                        timeout=120,
                    )
                    if rs.returncode != 0:
                        msg = "camera stabilization did not update"
                        warnings.append(msg)
                        print("Warning (%s): %s" % (clip, msg), file=sys.stderr, flush=True)
                except Exception as e:
                    msg = "camera stabilization did not update: %s" % e
                    warnings.append(msg)
                    print("Warning (%s): %s" % (clip, msg), file=sys.stderr, flush=True)

            try:
                subprocess.run(
                    [uv, "run", "python", "lab/measure.py", marker_arg],
                    cwd=ROOT,
                    env=env,
                    check=True,
                    capture_output=True,
                    timeout=120,
                )
            except Exception as e:
                detail = getattr(e, "stderr", b"") or b""
                return self._json(500, {"error": "saved the marker, but the numbers did not update: %s %s" % (e, detail[-300:].decode("utf8", "replace"))})

            try:
                r3 = subprocess.run(
                    [uv, "run", "python", "lab/fuse3d.py", marker_arg],
                    cwd=ROOT,
                    env=env,
                    check=False,
                    capture_output=True,
                    timeout=120,
                )
                if r3.returncode != 0:
                    msg = "3D avatar did not rebuild"
                    warnings.append(msg)
                    print("Warning (%s): %s" % (clip, msg), file=sys.stderr, flush=True)
            except Exception as e:
                msg = "3D avatar did not rebuild: %s" % e
                warnings.append(msg)
                print("Warning (%s): %s" % (clip, msg), file=sys.stderr, flush=True)

            key = os.path.join("answer_key", "rory-gears-2019.json")
            if clip == "rory-sim" and os.path.isfile(os.path.join(ROOT, key)):
                try:
                    subprocess.run(
                        [uv, "run", "python", "lab/score.py", clip, key, "--no-history"],
                        cwd=ROOT,
                        env=env,
                        check=True,
                        capture_output=True,
                        timeout=120,
                    )
                except Exception as e:
                    detail = getattr(e, "stderr", b"") or b""
                    return self._json(500, {"error": "saved the marker, but the score did not update: %s %s" % (e, detail[-300:].decode("utf8", "replace"))})

        resp = {"ok": True, "p": pos, "frame": frame, "was": old}
        if warnings:
            resp["warning"] = "; ".join(warnings)
        return self._json(200, resp)

    def do_POST(self):
        if not self._host_ok():
            return
        bare = self.path.split("?", 1)[0]
        routes = {
            "/api/add-swing": self._add_swing,
            "/api/marker": self._set_marker,
            "/api/delete-swing": self._delete_swing,
            "/api/update-swing": self._update_swing,
        }
        handler = routes.get(bare)
        if handler is None:
            return self._json(404, {"error": "unknown address"})
        if not self._allowed():
            return self._json(403, {"error": "not allowed from this page"})
        try:
            req = self._read_json_body()
        except Exception as e:
            return self._json(400, {"error": "bad request: %s" % e})
        return handler(req)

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
        print("Warning: serving on %s lets other computers on the network open OpenSwing. It has no password." % args.host, flush=True)
        ALLOWED_HOSTS.add(args.host.lower())

    LabHandler._load_persisted_jobs()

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
