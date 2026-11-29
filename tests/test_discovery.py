# -*- coding: utf-8 -*-
"""Tests for multi-drive, all-folder, registry, and structural backend discovery."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agypatch import config as cfg  # noqa: E402


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_extract_install_bases_handles_icon_uninstall_and_ide_layouts(self):
        icon = r"D:\CustomTools\MyEditor\Antigravity.exe,0"
        uninst = r'"E:\PortableApps\AG\_\Uninstall Antigravity.exe" /currentuser'
        plain = r"F:\Apps\Antigravity IDE"

        icon_bases = [str(p).lower() for p in cfg._extract_install_bases(icon)]
        uninst_bases = [str(p).lower() for p in cfg._extract_install_bases(uninst)]
        plain_bases = [str(p).lower() for p in cfg._extract_install_bases(plain)]

        self.assertIn(r"d:\customtools\myeditor", icon_bases)
        self.assertIn(r"e:\portableapps\ag", uninst_bases)
        self.assertIn(r"e:\portableapps\ag\_", uninst_bases)
        self.assertIn(r"f:\apps\antigravity ide", plain_bases)

    def test_is_install_dir_recognizes_arbitrary_custom_folders(self):
        custom = self.root / "MyOddFolder" / "RandomName" / "resources" / "bin" / "language_server.exe"
        custom.parent.mkdir(parents=True)
        custom.write_bytes(b"\x00" * 128)
        self.assertFalse(cfg.is_install_dir(custom), "no sibling host binary or product.json yet")

        prod = self.root / "MyOddFolder" / "RandomName" / "resources" / "app" / "product.json"
        prod.parent.mkdir(parents=True)
        prod.write_text('{"version": "2.99.0"}', encoding="utf-8")
        self.assertTrue(cfg.is_install_dir(custom))
        self.assertEqual(cfg.product_version(custom), "2.99.0")

        stray_cli = self.root / "cli_bin" / "agy.exe"
        stray_cli.parent.mkdir(parents=True)
        stray_cli.write_bytes(b"\x00" * 128)
        self.assertFalse(cfg.is_install_dir(stray_cli))

    def test_scan_all_drives_finds_non_program_folders_across_drives(self):
        drive_c = self.root / "drive_c"
        drive_d = self.root / "drive_d"
        drive_e = self.root / "drive_e"
        (drive_c / "Users").mkdir(parents=True)
        (drive_d / "Games").mkdir(parents=True)
        target = drive_e / "Work" / "PortableBox" / "resources" / "bin" / "language_server.exe"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"X" * 200)
        # Neighboring host executable marks it as an install tree even with odd folder name
        (drive_e / "Work" / "PortableBox" / "Antigravity IDE.exe").write_bytes(b"host")

        with mock.patch.object(cfg, "MIN_BACKEND_BYTES", 50), \
                mock.patch.object(cfg, "_windows_drives", return_value=[drive_c, drive_d, drive_e]):
            hits = cfg._scan_all_drives()

        self.assertEqual([h.resolve() for h in hits], [target.resolve()])
        self.assertTrue(cfg.is_install_dir(hits[0]))

    def test_all_drive_install_beats_path_cli_agy(self):
        drive_d = self.root / "drive_d"
        cli_dir = self.root / "path_cli"
        cli_dir.mkdir(parents=True)
        stray_agy = cli_dir / ("agy.exe" if os.name == "nt" else "agy")
        stray_agy.write_bytes(b"CLI" * 100)

        real_ls = drive_d / "Software" / "AnyDir" / "resources" / "bin" / "language_server.exe"
        real_ls.parent.mkdir(parents=True)
        real_ls.write_bytes(b"LS" * 100)
        (drive_d / "Software" / "AnyDir" / "Antigravity.exe").write_bytes(b"host")

        env = os.environ.copy()
        env.pop(cfg.ENV_EXE, None)
        env.pop(cfg.ENV_SKIP_DRIVE_SCAN, None)
        env["PATH"] = str(cli_dir)

        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(cfg, "MIN_BACKEND_BYTES", 50), \
                mock.patch.object(cfg, "_running_install_candidates", return_value=([], [])), \
                mock.patch.object(cfg, "_registry_install_bases", return_value=[]), \
                mock.patch.object(cfg, "_shortcut_install_bases", return_value=[]), \
                mock.patch.object(cfg, "_standard_windows_bases", return_value=[]), \
                mock.patch.object(cfg, "_windows_drives", return_value=[drive_d]):
            found = cfg.discover_exe()

        self.assertEqual(found, real_ls.resolve())

    def test_registry_base_resolves_without_all_drive_crawl(self):
        custom_root = self.root / "F_Custom" / "AG_IDE"
        ls = custom_root / "_" / "resources" / "bin" / "language_server.exe"
        ls.parent.mkdir(parents=True)
        ls.write_bytes(b"LS" * 100)
        (custom_root / "_" / "Antigravity IDE.exe").write_bytes(b"host")

        with mock.patch.object(cfg, "MIN_BACKEND_BYTES", 50), \
                mock.patch.object(cfg, "_running_install_candidates", return_value=([], [])), \
                mock.patch.object(cfg, "_registry_install_bases", return_value=[custom_root]), \
                mock.patch.object(cfg, "_shortcut_install_bases", return_value=[]), \
                mock.patch.object(cfg, "_standard_windows_bases", return_value=[]), \
                mock.patch.object(cfg, "_scan_all_drives", side_effect=AssertionError("must not crawl when Tier 1 hits")):
            found = cfg.discover_exe()

        self.assertEqual(found, ls.resolve())


if __name__ == "__main__":
    unittest.main()
