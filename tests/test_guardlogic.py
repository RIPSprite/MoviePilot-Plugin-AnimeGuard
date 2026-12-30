"""Tests for AnimeGuard decision engine and Dry-Run simulator."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from plugins.animeguard.config import GuardConfig
from plugins.animeguard.guardlogic import (
    compare,
    dry_run_directory,
    dry_run_file,
    evaluate_transfer,
    infer,
    peers,
    tag,
)
from plugins.animeguard.initial import INITIAL


class GuardLogicTests(unittest.TestCase):
    def test_tag_parsing(self) -> None:
        self.assertEqual(tag(Path("Show - S02E14.mkv")), (2, 14))
        self.assertEqual(tag(Path("Show.s01e001.1080p.mp4")), (1, 1))
        self.assertIsNone(tag(Path("Show - 05.mkv")))

    def test_extras_and_pack_blocking(self) -> None:
        cfg = GuardConfig()
        r1, f1 = infer(Path("/dl/Show/[Sub] Show OVA 01.mkv"), "123", (1, 1), {1: [1, 2]}, INITIAL, cfg)
        self.assertEqual(r1, "特典或短篇指向正片")
        self.assertIsNone(f1)

        r2, f2 = infer(Path("/dl/Show/[Sub] Show [01-12].mkv"), "123", (1, 1), {1: list(range(1, 13))}, INITIAL, cfg)
        self.assertEqual(r2, "合集文件指向单集")
        self.assertIsNone(f2)

        # S00 specials pass through
        r3, f3 = infer(Path("/dl/Show/[Sub] Show OVA 01.mkv"), "123", (0, 1), {1: [1, 2]}, INITIAL, cfg)
        self.assertEqual((r3, f3), ("", None))

    def test_custom_extra_pattern_and_title_rules(self) -> None:
        cfg = GuardConfig.from_dict(
            {
                "extra_patterns": "Haiyoru[!！. ]+Nyaruani",
                "title_rules": (
                    "45254 | Nyaruko[- .]san[ ._-]+F\\b | block | | 独立篇\n"
                    "45254 | Nyaruko[- .]san[ ._-]+W\\b | force_season | 2 | 第二季\n"
                ),
            }
        )
        r_extra, _ = infer(Path("/dl/Show/Haiyoru! Nyaruani 01.mkv"), "45254", (1, 1), {1: list(range(1, 13))}, INITIAL, cfg)
        self.assertEqual(r_extra, "特典或短篇指向正片")

        r_block, _ = infer(Path("/dl/Show/Nyaruko-san F 01.mkv"), "45254", (1, 1), {1: list(range(1, 13))}, INITIAL, cfg)
        self.assertEqual(r_block, "独立篇")

        r_fix, fix = infer(
            Path("/dl/Show/Nyaruko-san W - 05.mkv"),
            "45254",
            (1, 5),
            {1: list(range(1, 13)), 2: list(range(1, 13))},
            INITIAL,
            cfg,
        )
        self.assertEqual(r_fix, "明确季号修正")
        self.assertEqual(fix, (2, 5))

    def test_one_piece_tracker_opt_in(self) -> None:
        cfg_off = GuardConfig.from_dict({"enable_one_piece_tracker": False})
        r_off, f_off = infer(Path("/dl/OP/One Piece - 1160.mkv"), "37854", (1, 1), {}, INITIAL, cfg_off)
        self.assertEqual((r_off, f_off), ("", None))

        cfg_on = GuardConfig.from_dict({"enable_one_piece_tracker": True})
        r_on, f_on = infer(Path("/dl/OP/One Piece - 1160.mkv"), "37854", (1, 1), {}, INITIAL, cfg_on)
        self.assertEqual(r_on, "绝对集号修正")
        self.assertEqual(f_on, (23, 1160))

        r_movie, _ = infer(Path("/dl/OP/One Piece Film Red 2022.mkv"), "37854", (1, 1), {}, INITIAL, cfg_on)
        self.assertEqual(r_movie, "疑似非动画正片")

    def test_continuous_numbering_split(self) -> None:
        cfg = GuardConfig()
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            for ep in range(1, 25):
                (folder / f"[Sub] Show - {ep:02d}.mkv").write_bytes(b"0")
            seasons = {1: list(range(1, 13)), 2: list(range(1, 13))}
            r, fix = infer(folder / "[Sub] Show - 15.mkv", "999", (1, 15), seasons, INITIAL, cfg)
            self.assertEqual(r, "连续编号修正")
            self.assertEqual(fix, (2, 3))

    def test_compare_thresholds_and_upgrade(self) -> None:
        cfg = GuardConfig.from_dict(
            {"min_resolution_ratio": 0.85, "min_duration_ratio": 0.70, "max_duration_ratio": 1.65, "min_baseline_duration": 600}
        )
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "new.mkv"
            old = Path(td) / "old.mkv"
            src.write_bytes(b"new")
            old.write_bytes(b"old")

            # Upgrade allowed
            self.assertEqual(compare(src, old, cfg=cfg, read=lambda p: (2.0, 1440.0) if p == src else (1.0, 1440.0)), "")
            # Downgrade blocked
            self.assertEqual(compare(src, old, cfg=cfg, read=lambda p: (0.67, 1440.0) if p == src else (1.0, 1440.0)), "降分辨率")
            # Short duration anomaly blocked
            self.assertEqual(compare(src, old, cfg=cfg, read=lambda p: (1.0, 300.0) if p == src else (1.0, 1440.0)), "同集时长异常")
            # Long duration anomaly blocked
            self.assertEqual(compare(src, old, cfg=cfg, read=lambda p: (1.0, 3000.0) if p == src else (1.0, 1440.0)), "同集时长异常")

    def test_concurrent_reservation_and_dry_run(self) -> None:
        cfg = GuardConfig.from_dict({"reserve_seconds": 180})
        with tempfile.TemporaryDirectory() as td:
            src1 = Path(td) / "src1.mkv"
            src2 = Path(td) / "src2.mkv"
            target = Path(td) / "Show {tmdbid=100}" / "Season 01" / "Show - S01E01.mkv"
            target.parent.mkdir(parents=True)
            src1.write_bytes(b"1")
            src2.write_bytes(b"2")

            reserved = {}
            d1 = evaluate_transfer(src1, target, "100", {1: [1]}, INITIAL, cfg, reserved=reserved, now=1000.0, update_reservation=True)
            self.assertEqual(d1.action, "allow")

            d2 = evaluate_transfer(src2, target, "100", {1: [1]}, INITIAL, cfg, reserved=reserved, now=1010.0, update_reservation=True)
            self.assertEqual(d2.action, "block")
            self.assertEqual(d2.reason, "短时间内不同文件指向同一集")

            # After reservation expires, allowed again
            d3 = evaluate_transfer(src2, target, "100", {1: [1]}, INITIAL, cfg, reserved=reserved, now=1300.0, update_reservation=True)
            self.assertEqual(d3.action, "allow")

            # Dry-run file helper
            dr = dry_run_file(Path("/dl/Show/Show OVA 01.mkv"), target, "100", {1: [1]}, INITIAL, cfg)
            self.assertEqual(dr.decision.action, "block")

    def test_dry_run_directory_scan(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dl = Path(td) / "dl"
            media = Path(td) / "media"
            show_dir = dl / "DemoShow"
            show_dir.mkdir(parents=True)
            (show_dir / "DemoShow - S01E01.mkv").write_bytes(b"a")
            (show_dir / "DemoShow OVA - S01E02.mkv").write_bytes(b"b")
            cfg = GuardConfig.from_dict({"path_pairs": f"{dl} => {media}"})
            items = dry_run_directory(cfg, INITIAL, limit=20)
            self.assertEqual(len(items), 2)
            actions = {Path(i.src).name: i.decision.action for i in items}
            self.assertEqual(actions["DemoShow - S01E01.mkv"], "allow")
            self.assertEqual(actions["DemoShow OVA - S01E02.mkv"], "block")
            self.assertEqual(peers(media / "nonexistent" / "Show - S01E01.mkv"), [])


if __name__ == "__main__":
    unittest.main()
