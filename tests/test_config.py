"""Tests for AnimeGuard configuration parsing and resolution helpers."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from plugins.animeguard.config import (
    GuardConfig,
    parse_extra_patterns,
    parse_path_pairs,
    parse_seasons_spec,
    parse_title_rules,
    resolve_api_base_url,
    resolve_ffprobe_path,
)


class ConfigTests(unittest.TestCase):
    def test_safe_defaults(self) -> None:
        cfg = GuardConfig.from_dict(None)
        self.assertFalse(cfg.enabled)
        self.assertTrue(cfg.dry_run_only)
        self.assertFalse(cfg.auto_correct)
        self.assertFalse(cfg.guard_all_local)
        self.assertFalse(cfg.enable_one_piece_tracker)
        self.assertEqual(cfg.path_pairs, [])
        self.assertFalse(cfg.matches_paths(Path("/downloads/a.mkv"), Path("/media/a.mkv")))

    def test_legacy_correct_key_mapping(self) -> None:
        cfg = GuardConfig.from_dict({"enabled": True, "correct": True})
        self.assertTrue(cfg.enabled)
        self.assertTrue(cfg.auto_correct)

    def test_parse_path_pairs_and_comments(self) -> None:
        text = """
        # comment line
        /downloads/anime => /media/anime
        /vol2/dl -> /vol2/media
        invalid_line
        """
        pairs, warns = parse_path_pairs(text)
        self.assertEqual(len(pairs), 2)
        self.assertEqual(pairs[0].source, "/downloads/anime")
        self.assertEqual(pairs[0].target, "/media/anime")
        self.assertEqual(pairs[1].source, "/vol2/dl")
        self.assertEqual(len(warns), 1)

        cfg = GuardConfig.from_dict({"path_pairs": text})
        self.assertTrue(cfg.matches_paths(Path("/downloads/anime/Show/01.mkv"), Path("/media/anime/Show/S01E01.mkv")))
        self.assertFalse(cfg.matches_paths(Path("/downloads/movies/Film.mkv"), Path("/media/movies/Film.mkv")))

    def test_guard_all_local_opt_in(self) -> None:
        cfg = GuardConfig.from_dict({"guard_all_local": True})
        self.assertTrue(cfg.matches_paths(Path("/any/src/a.mkv"), Path("/any/dst/a.mkv")))

    def test_parse_extra_patterns_handles_invalid_regex(self) -> None:
        pats, warns = parse_extra_patterns("Mini[ ._-]*Anime\n[unclosed\n# ignored")
        self.assertEqual(len(pats), 1)
        self.assertEqual(len(warns), 1)
        self.assertIsNotNone(pats[0].search("Show Mini_Anime 01"))

    def test_parse_title_rules_pipe_and_json(self) -> None:
        pipe_rules, pipe_warns = parse_title_rules(
            "45254 | Nyaruko[- .]san[ ._-]+F\\b | block | | 独立篇\n"
            "45254 | Nyaruko[- .]san[ ._-]+W\\b | force_season | 2 | 第二季\n"
            "* | Director.Cut | block | | 特别版\n"
            "badline\n"
        )
        self.assertEqual(len(pipe_rules), 3)
        self.assertEqual(len(pipe_warns), 1)
        self.assertEqual(pipe_rules[1].action, "force_season")
        self.assertEqual(pipe_rules[1].value, 2)
        self.assertEqual(pipe_rules[2].tmdb_id, "")

        json_rules, json_warns = parse_title_rules(
            '[{"tmdb_id":"45254","pattern":"Nyaruko.*W","action":"force_season","value":2,"reason":"S2"}]'
        )
        self.assertEqual(len(json_rules), 1)
        self.assertEqual(json_warns, [])

    def test_parse_seasons_spec(self) -> None:
        self.assertEqual(parse_seasons_spec("1:3,2:2"), {1: [1, 2, 3], 2: [1, 2]})
        self.assertEqual(parse_seasons_spec("1:1-2,2:10-11"), {1: [1, 2], 2: [10, 11]})
        self.assertEqual(parse_seasons_spec('{"1": 2, "2": [5, 6]}'), {1: [1, 2], 2: [5, 6]})

    def test_resolve_ffprobe_and_api_base(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "ffprobe"
            fake.write_text("fake", encoding="utf-8")
            self.assertEqual(resolve_ffprobe_path(str(fake)), str(fake))
            self.assertIsNone(resolve_ffprobe_path(str(Path(td) / "missing")))

        with mock.patch("plugins.animeguard.config.shutil.which", return_value="/usr/bin/ffprobe"):
            self.assertEqual(resolve_ffprobe_path(""), "/usr/bin/ffprobe")

        self.assertEqual(resolve_api_base_url("", 3005), "http://127.0.0.1:3005/api/v1/")
        self.assertEqual(resolve_api_base_url("http://127.0.0.1:8080/api/v1", 3001), "http://127.0.0.1:8080/api/v1/")


if __name__ == "__main__":
    unittest.main()
