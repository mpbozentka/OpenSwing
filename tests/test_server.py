"""HTTP integration and security tests for serve.py."""

from functools import partial
import http.client
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import serve


class _FakeHeaders(dict):
    def get(self, key, default=None):
        return super().get(key, default)


class TestServeAPI(unittest.TestCase):
    """Run serve.LabHandler on an ephemeral localhost port inside an isolated sandbox."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.sandbox = Path(cls._tmp.name)

        # Populate sandbox with real built-in configs and static viewer files (no mutation of real repo)
        for rel in (
            "markers/rory-sim.json",
            "markers/rory-iron.json",
            "out/rory-sim/swing.json",
            "out/rory-sim/face-on/result.json",
            "out/rory-iron/swing.json",
            "viewer/index.html",
            "viewer/app.js",
            "viewer/vendor/three.module.min.js",
        ):
            src = ROOT / rel
            dst = cls.sandbox / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_file():
                shutil.copy2(src, dst)
            else:
                dst.write_text("{}")

        # Private files that must NEVER be served
        (cls.sandbox / "serve.py").write_text("# secret server source\n")
        (cls.sandbox / "answer_key").mkdir(parents=True, exist_ok=True)
        (cls.sandbox / "answer_key" / "rory-gears-2019.json").write_text('{"secret": true}\n')

        # Symlink traversal traps inside served directories
        os.symlink(cls.sandbox / "serve.py", cls.sandbox / "out" / "link-to-serve.py")
        os.symlink(
            cls.sandbox / "answer_key" / "rory-gears-2019.json",
            cls.sandbox / "viewer" / "link-to-key.json",
        )
        outside = Path(cls._tmp.name).parent
        os.symlink(outside, cls.sandbox / "viewer" / "link-outside")

        # Patch serve module globals cleanly
        cls._orig_root = serve.ROOT
        cls._orig_real_root = serve.REAL_ROOT
        cls._orig_jobs = dict(serve.LabHandler.jobs)
        cls._orig_quiet = os.environ.get("LAB_QUIET")

        serve.ROOT = str(cls.sandbox)
        serve.REAL_ROOT = os.path.realpath(str(cls.sandbox))
        serve.LabHandler.jobs.clear()
        os.environ["LAB_QUIET"] = "1"

        handler = partial(serve.LabHandler, directory=str(cls.sandbox))
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

        serve.ROOT = cls._orig_root
        serve.REAL_ROOT = cls._orig_real_root
        serve.LabHandler.jobs.clear()
        serve.LabHandler.jobs.update(cls._orig_jobs)
        if cls._orig_quiet is None:
            os.environ.pop("LAB_QUIET", None)
        else:
            os.environ["LAB_QUIET"] = cls._orig_quiet
        cls._tmp.cleanup()

    def _request(self, method, path, body=None, headers=None):
        hdrs = dict(headers or {})
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_headers, data
        finally:
            conn.close()

    def _raw_request(self, raw_bytes):
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(raw_bytes)
            chunks = []
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
        raw = b"".join(chunks)
        head, _, body = raw.partition(b"\r\n\r\n")
        status_line = head.split(b"\r\n", 1)[0].decode("latin1")
        code = int(status_line.split(" ", 2)[1])
        return code, body

    def _post_json(self, path, payload, origin=None):
        raw = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(raw)),
        }
        if origin is not None:
            headers["Origin"] = origin
        return self._request("POST", path, body=raw, headers=headers)

    def test_host_header_rejection(self):
        status, _, data = self._request(
            "GET",
            "/api/swings",
            headers={"Host": "evil.example.com"},
        )
        self.assertEqual(status, 403)
        self.assertIn("error", json.loads(data))

    def test_allowed_origin_helper(self):
        handler = serve.LabHandler.__new__(serve.LabHandler)
        for ok_origin in (
            "",
            "http://127.0.0.1:8765",
            "http://localhost:8765",
            "http://[::1]:8765",
            "http://127.0.0.1",
        ):
            handler.headers = _FakeHeaders({"Origin": ok_origin})
            self.assertTrue(handler._allowed(), f"Expected _allowed() to accept {ok_origin!r}")

        for bad_origin in (
            "http://evil.com",
            "http://evil.com:8765",
            "http://localhost.evil.com:8765",
            "https://127.0.0.1:8765",
        ):
            handler.headers = _FakeHeaders({"Origin": bad_origin})
            self.assertFalse(handler._allowed(), f"Expected _allowed() to reject {bad_origin!r}")

    def test_symlink_traversal_and_non_served_dirs_blocked(self):
        blocked_paths = [
            "/serve.py",
            "/answer_key/rory-gears-2019.json",
            "/../serve.py",
            "/viewer/../../serve.py",
            "/out/link-to-serve.py",
            "/viewer/link-to-key.json",
            "/viewer/link-outside",
        ]
        for path in blocked_paths:
            with self.subTest(path=path):
                status, _, _ = self._request("GET", path)
                self.assertEqual(status, 404, f"Expected 404 for {path}, got {status}")

    def test_cache_control_headers(self):
        status, hdrs, _ = self._request("GET", "/api/swings")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("cache-control"), "no-store")

        status, hdrs, _ = self._request("GET", "/out/rory-sim/swing.json")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("cache-control"), "no-store")

        status, hdrs, _ = self._request("GET", "/viewer/vendor/three.module.min.js")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("cache-control"), "public, max-age=86400")

        status, hdrs, _ = self._request("GET", "/viewer/app.js")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("cache-control"), "no-cache")

    def test_get_swings_includes_builtins_with_expected_fields(self):
        status, _, data = self._request("GET", "/api/swings")
        self.assertEqual(status, 200)
        swings = {s["clip"]: s for s in json.loads(data)["swings"]}
        self.assertIn("rory-sim", swings)
        self.assertIn("rory-iron", swings)
        for clip in ("rory-sim", "rory-iron"):
            entry = swings[clip]
            self.assertIn("has_raw", entry)
            self.assertFalse(entry["has_raw"])
            self.assertIs(entry["can_delete"], False)
            self.assertIn("club", entry)

    def test_post_marker_on_builtin_rory_sim_rejected_without_mutating_file(self):
        mfile = self.sandbox / "markers" / "rory-sim.json"
        before = mfile.read_bytes()

        status, _, data = self._post_json(
            "/api/marker",
            {"clip": "rory-sim", "view": "face-on", "p": "P2", "frame": 150},
            origin=f"http://127.0.0.1:{self.port}",
        )
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(data))
        self.assertEqual(mfile.read_bytes(), before, "markers/rory-sim.json must not be modified")

    def test_put_upload_rejects_malformed_content_length_and_conflict(self):
        # Malformed Content-Length over raw socket -> 400
        raw_req = (
            f"PUT /api/upload?clip=temp-upload&view=face-on&name=clip.mp4 HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n"
            f"Origin: http://127.0.0.1:{self.port}\r\n"
            f"Content-Length: not-a-number\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        code, body = self._raw_request(raw_req)
        self.assertEqual(code, 400)
        self.assertIn("error", json.loads(body))

        # Conflict with existing built-in rory-sim -> 409
        status, _, data = self._request(
            "PUT",
            "/api/upload?clip=rory-sim&view=face-on&name=clip.mp4",
            body=b"0000ftypmp42",
            headers={
                "Origin": f"http://127.0.0.1:{self.port}",
                "Content-Length": "12",
            },
        )
        self.assertEqual(status, 409)
        self.assertIn("error", json.loads(data))

    def test_post_add_swing_rejects_out_of_range_height(self):
        for bad_h in (0, -5, 200):
            with self.subTest(height_in=bad_h):
                status, _, data = self._post_json(
                    "/api/add-swing",
                    {
                        "clip": "test-bad-height",
                        "title": "Test Swing",
                        "height_in": bad_h,
                    },
                    origin=f"http://127.0.0.1:{self.port}",
                )
                self.assertEqual(status, 400)
                self.assertIn("error", json.loads(data))

    def test_delete_swing_refuses_builtin_and_archives_temp_clip(self):
        # Built-in rory-sim refused with 400
        status, _, data = self._post_json(
            "/api/delete-swing",
            {"clip": "rory-sim"},
            origin=f"http://127.0.0.1:{self.port}",
        )
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(data))

        # Create a temporary fake clip in sandbox
        clip = "temp-delete-me"
        mfile = self.sandbox / "markers" / f"{clip}.json"
        out_dir = self.sandbox / "out" / clip
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "swing.json").write_text(json.dumps({"clip": clip, "title": "Temp", "views": {}}))
        mfile.write_text(json.dumps({"clip": clip, "title": "Temp", "height_in": 70, "views": {}}))
        lib_file = self.sandbox / "library.json"
        lib_data = json.loads(lib_file.read_text()) if lib_file.is_file() else {}
        lib_data[clip] = {"person": "Test", "name": "Temp", "kind": "student", "club": "iron"}
        lib_file.write_text(json.dumps(lib_data, indent=1))

        status, _, data = self._post_json(
            "/api/delete-swing",
            {"clip": clip},
            origin=f"http://127.0.0.1:{self.port}",
        )
        self.assertEqual(status, 200)
        payload = json.loads(data)
        self.assertTrue(payload.get("ok"))
        archived_rel = payload["archived_to"]
        archived_path = self.sandbox / archived_rel

        # Archived files exist in _archive/ and originals removed from live folders + library.json
        self.assertTrue((archived_path / "markers" / f"{clip}.json").is_file())
        self.assertTrue((archived_path / "out" / clip / "swing.json").is_file())
        self.assertFalse(mfile.exists())
        self.assertFalse(out_dir.exists())
        updated_lib = json.loads(lib_file.read_text())
        self.assertNotIn(clip, updated_lib)

        # Clean up test archive folder explicitly
        shutil.rmtree(archived_path)

    def test_update_swing_updates_metadata_and_rejects_invalid_height(self):
        clip = "temp-update-me"
        mfile = self.sandbox / "markers" / f"{clip}.json"
        mfile.write_text(json.dumps({
            "clip": clip,
            "title": "Old Person \u00b7 Old Name",
            "handed": "right",
            "height_in": 70,
            "views": {},
        }))
        lib_file = self.sandbox / "library.json"
        lib_data = json.loads(lib_file.read_text()) if lib_file.is_file() else {}
        lib_data[clip] = {"person": "Old Person", "name": "Old Name", "kind": "student", "club": "iron"}
        lib_file.write_text(json.dumps(lib_data, indent=1))

        try:
            # Invalid height rejected with 400
            for bad_h in (0, -5, 200, "tall"):
                with self.subTest(height_in=bad_h):
                    status, _, data = self._post_json(
                        "/api/update-swing",
                        {
                            "clip": clip,
                            "person": "Jane Doe",
                            "name": "7 Iron",
                            "kind": "student",
                            "club": "iron",
                            "height_in": bad_h,
                        },
                        origin=f"http://127.0.0.1:{self.port}",
                    )
                    self.assertEqual(status, 400)
                    self.assertIn("error", json.loads(data))

            # Valid update persists to both markers/<clip>.json and library.json
            status, _, data = self._post_json(
                "/api/update-swing",
                {
                    "clip": clip,
                    "person": "Jane Doe",
                    "name": "Driver FO",
                    "kind": "model",
                    "club": "driver",
                    "height_in": 66,
                    "left": True,
                },
                origin=f"http://127.0.0.1:{self.port}",
            )
            self.assertEqual(status, 200)
            resp = json.loads(data)
            self.assertTrue(resp.get("ok"))
            self.assertEqual(resp["title"], "Jane Doe \u00b7 Driver FO")

            cfg = json.loads(mfile.read_text())
            self.assertEqual(cfg["title"], "Jane Doe \u00b7 Driver FO")
            self.assertEqual(cfg["height_in"], 66)
            self.assertEqual(cfg["handed"], "left")

            updated_lib = json.loads(lib_file.read_text())
            self.assertEqual(updated_lib[clip]["person"], "Jane Doe")
            self.assertEqual(updated_lib[clip]["name"], "Driver FO")
            self.assertEqual(updated_lib[clip]["kind"], "model")
            self.assertEqual(updated_lib[clip]["club"], "driver")
            self.assertEqual(updated_lib[clip]["height_in"], 66)
            self.assertIs(updated_lib[clip]["left"], True)
        finally:
            if mfile.exists():
                mfile.unlink()
            if lib_file.is_file():
                lib_after = json.loads(lib_file.read_text())
                lib_after.pop(clip, None)
                lib_file.write_text(json.dumps(lib_after, indent=1))


if __name__ == "__main__":
    unittest.main()
