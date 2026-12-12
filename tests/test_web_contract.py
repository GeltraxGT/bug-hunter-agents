"""Slice C web-demo contract tests (stdlib only, no network)."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"

EXTERNAL_REF = re.compile(
    r"""(?:src|href)\s*=\s*["']\s*(?:https?:)?//"""
    r"""|url\(\s*["']?\s*(?:https?:)?//"""
    r"""|@import\s+(?:url\()?\s*["']\s*(?:https?:)?//""",
    re.IGNORECASE,
)


def read(path):
    return path.read_text(encoding="utf-8")


class WebContractTest(unittest.TestCase):
    def test_demo_files_exist(self):
        for name in ("index.html", "hunt.js", "hunt.css"):
            self.assertTrue((WEB / name).is_file(), f"missing web/{name}")
        self.assertTrue((ROOT / "index.html").is_file(), "missing root index.html")

    def test_no_external_resource_refs(self):
        for path in (WEB / "index.html", WEB / "hunt.js", WEB / "hunt.css",
                     ROOT / "index.html"):
            text = read(path)
            self.assertIsNone(EXTERNAL_REF.search(text),
                              f"external resource ref in {path.name}")
            # Stronger: no http(s) URLs at all in the demo files.
            self.assertNotIn("http://", text, path.name)
            self.assertNotIn("https://", text, path.name)

    def test_honest_label_present(self):
        html = read(WEB / "index.html").lower()
        self.assertIn("in-browser simulation", html)
        self.assertIn("seeded bugs", html)
        self.assertIn("toy targets", html)

    def test_loading_and_reduced_motion_hooks(self):
        html = read(WEB / "index.html")
        css = read(WEB / "hunt.css")
        js = read(WEB / "hunt.js")
        self.assertIn('id="loading"', html)
        self.assertIn("Loading hunt", html)
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn("prefers-reduced-motion", js)

    def test_controls_and_hunters_present(self):
        html = read(WEB / "index.html")
        for hook in ('id="btn-play"', 'id="btn-step"', 'id="btn-reset"',
                     'id="seed"', 'id="speed"', 'aria-live="polite"'):
            self.assertIn(hook, html)
        for hunter in ("Boundary", "Mutation", "Stateful"):
            self.assertIn(hunter, html)
        self.assertIn("leaderboard", html.lower())
        self.assertIn("minimisation", html.lower())

    def test_favicon_inline_no_404(self):
        html = read(WEB / "index.html")
        self.assertIn('rel="icon"', html)
        self.assertIn("data:image/svg+xml", html)

    def test_root_redirect_targets_web(self):
        html = read(ROOT / "index.html")
        self.assertIn("url=web/", html)
        self.assertIn('href="web/"', html)


if __name__ == "__main__":
    unittest.main()
