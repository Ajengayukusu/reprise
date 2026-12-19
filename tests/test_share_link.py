"""Shareable playground link proof.

The playground case (rule A, why candidate, compare rule B) lives in
the URL fragment, so a copied link opens the exact case with no
server. tests/share_link_check.js runs the real encode and decode
functions from docs/playground.js under Node: round trips, defaults
omitted, floating zone carried explicitly, and hostile fragments
(unknown, repeated, malformed, overlong, control characters, markup)
that must never throw and must fall back or reject by name. This
wrapper also pins the page defaults in docs/index.html to the
defaults the codec omits, so the two cannot drift apart silently.
Skipped when Node is not installed, like the playground battery.
"""

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(shutil.which("node"), "Node is not installed")
class ShareLink(unittest.TestCase):
    def test_encode_decode_and_hostile_fragments(self):
        proc = subprocess.run(
            ["node", str(ROOT / "tests" / "share_link_check.js")],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0,
                         "share link checks failed:\n" + proc.stderr)
        self.assertIn('"checks"', proc.stdout)

    def test_page_defaults_match_codec_defaults(self):
        html = (ROOT / "docs" / "index.html").read_text(
            encoding="utf-8")
        # The codec omits values equal to SHARE_DEFAULTS, so each
        # default must be the value the page itself starts with.
        for value in ("2026-01-30T09:00",
                      "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
                      "2026-02-20T09:00",
                      "2026-01-25T09:00",
                      "FREQ=MONTHLY;COUNT=6"):
            self.assertIn(f'value="{value}"', html)
        self.assertIn(
            '<option value="Asia/Jakarta" selected>', html)

    def test_copy_link_affordance_is_on_the_page(self):
        html = (ROOT / "docs" / "index.html").read_text(
            encoding="utf-8")
        self.assertIn('id="copy-link"', html)
        self.assertIn("Copy shareable link", html)
        self.assertIn('id="share-status"', html)
        script = (ROOT / "docs" / "playground.js").read_text(
            encoding="utf-8")
        self.assertIn("replaceState", script)
        self.assertIn("restoreFromLink", script)
        # Restored values are assigned as values and text, never
        # parsed as markup.
        self.assertNotIn("innerHTML", script)


if __name__ == "__main__":
    unittest.main()
