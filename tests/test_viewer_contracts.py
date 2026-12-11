"""Static contract checks for viewer HTML, JS, ESM, and CSS."""

from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parent.parent
VIEWER = ROOT / "viewer"

CLASSIC_JS_FILES = [
    "app.js",
    "compare.js",
    "graphs.js",
    "swings.js",
    "figure.js",
]

# Element IDs created dynamically in JS rather than present statically in index.html.
DYNAMIC_IDS = {"labToast", "btnRory3d", "avatar3d"}


class TestViewerContracts(unittest.TestCase):
    """Verify JS syntax, HTML DOM contracts, font isolation, and CSS structure."""

    def _require_node(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not available on PATH")
        return node

    def test_classic_js_syntax(self):
        node = self._require_node()
        for name in CLASSIC_JS_FILES:
            path = VIEWER / name
            with self.subTest(file=name):
                self.assertTrue(path.is_file(), f"Missing {path}")
                res = subprocess.run(
                    [node, "--check", str(path)],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(
                    res.returncode,
                    0,
                    f"node --check failed for {name}:\n{res.stderr}",
                )

    def test_avatar3d_esm_syntax(self):
        node = self._require_node()
        path = VIEWER / "avatar3d.js"
        self.assertTrue(path.is_file(), f"Missing {path}")
        source = path.read_text(encoding="utf-8")
        res = subprocess.run(
            [node, "--input-type=module", "--check"],
            input=source,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"ESM parse check failed for avatar3d.js:\n{res.stderr}",
        )

    def test_index_html_no_google_fonts_and_no_sandbox_badge(self):
        html = (VIEWER / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("fonts.googleapis.com", html.lower())
        self.assertNotIn("fonts.gstatic.com", html.lower())
        self.assertNotRegex(html, r"\bSANDBOX\b")

    def test_app_js_referenced_ids_exist_in_index_html(self):
        html = (VIEWER / "index.html").read_text(encoding="utf-8")
        app_js = (VIEWER / "app.js").read_text(encoding="utf-8")

        html_ids = set(re.findall(r"""\bid=["']([A-Za-z0-9_-]+)["']""", html))
        js_ids = set(re.findall(r"""\$\(\s*["']#?([A-Za-z0-9_-]+)["']\s*\)""", app_js))
        self.assertGreater(len(js_ids), 20, "Expected app.js to reference DOM IDs via $()")

        missing = sorted(js_ids - html_ids - DYNAMIC_IDS)
        self.assertEqual(
            missing,
            [],
            f"Element IDs referenced by $() in viewer/app.js missing from index.html: {missing}",
        )

    def test_style_css_balanced_braces(self):
        css = (VIEWER / "style.css").read_text(encoding="utf-8")
        # Strip comments and quoted strings before checking brace nesting.
        stripped = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        stripped = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', "", stripped)

        depth = 0
        for idx, ch in enumerate(stripped):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                self.assertGreaterEqual(
                    depth,
                    0,
                    f"Unmatched closing brace near offset {idx} in viewer/style.css",
                )
        self.assertEqual(depth, 0, f"Unclosed braces in viewer/style.css (depth={depth})")


if __name__ == "__main__":
    unittest.main()
