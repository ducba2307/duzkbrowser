"""Guards for the CloakBrowser -> DuzkBrowser rename."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import duzk_engine
import duzk_mcp_server

ROOT = Path(__file__).resolve().parent.parent

# The only places allowed to carry the former name, and why.
ALLOWED = (
    r"Adapted from CloakBrowser \(MIT License, Copyright \(c\) 2026 CloakHQ\)",  # licence notice, must stay
    r"\.cloakbrowser-seed",  # seed file inside profiles / backups made by old versions
    r"cloak://",  # MCP resource addresses saved by existing clients
    r"cloak_mcp_server\.py|CloakBrowserApp|\"cloakbrowser\"|'cloakbrowser'",  # old MCP entry cleanup, spec exclude
)


class _Backend:
    def find_profiles(self, **_kwargs):
        return {"profiles": [{"id": "p1"}]}


class BrandRenameTests(unittest.TestCase):
    def _server(self):
        srv = duzk_mcp_server.McpStdioServer.__new__(duzk_mcp_server.McpStdioServer)
        srv.backend = _Backend()
        return srv

    def test_old_resource_address_reads_same_content(self) -> None:
        srv = self._server()
        new = srv._read_resource("duzk://profiles")["contents"][0]
        old = srv._read_resource("cloak://profiles")["contents"][0]
        self.assertEqual(new["text"], old["text"])
        # The reply names the address the client asked for.
        self.assertEqual((new["uri"], old["uri"]), ("duzk://profiles", "cloak://profiles"))

    def test_unknown_address_is_still_rejected(self) -> None:
        for uri in ("cloak://nope", "duzk://nope", "other://profiles"):
            with self.assertRaises(KeyError):
                self._server()._read_resource(uri)

    def test_source_has_no_leftover_old_name(self) -> None:
        files = [ROOT / "app.py", ROOT / "README.md"]
        for folder in ("src", "duzk_engine", "scripts", "extensions"):
            files += [p for p in (ROOT / folder).rglob("*") if p.suffix in {".py", ".ps1", ".bat", ".js", ".json", ".html"}]
        leftovers = []
        for path in files:
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if re.search("cloak", re.sub("|".join(ALLOWED), "", line), re.IGNORECASE):
                    leftovers.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()[:120]}")
        self.assertEqual(leftovers, [])

    def test_page_script_never_names_the_app(self) -> None:
        """The script runs inside every website, so it must not carry a recognisable name."""
        scripts = [duzk_engine.build_stealth_init_script(22334, {}, engine_kind="fingerprint_chromium") for _ in range(2)]
        for script in scripts:
            self.assertNotRegex(script.lower(), "duzk|cloak")
        # The run-once key is random per launch: a fixed one would be a new fingerprint.
        keys = [re.search(r'const RUN_KEY = "([0-9a-f]{32})"', script).group(1) for script in scripts]
        self.assertNotEqual(*keys)


if __name__ == "__main__":
    unittest.main()
