"""Tests for One Piece episode mapping and CustomIdentifiers management."""

from __future__ import annotations

import copy
import unittest

from plugins.animeguard.initial import INITIAL
from plugins.animeguard.opmap import (
    BEGIN,
    END,
    block,
    extract_managed_block,
    latest_episode,
    merge,
    strip_managed_block,
    summarize_op_diff,
    validate,
)


class OpMapTests(unittest.TestCase):
    def test_initial_map_is_valid(self) -> None:
        validate(INITIAL)
        self.assertEqual(latest_episode(INITIAL), 1180)
        self.assertEqual(INITIAL["22"][0], 1089)
        self.assertEqual(INITIAL["23"][0], 1156)

    def test_validate_rejects_gaps(self) -> None:
        broken = copy.deepcopy(INITIAL)
        broken["23"].pop(10)
        with self.assertRaises(ValueError):
            validate(broken)

    def test_block_excludes_hardcoded_nyaruko(self) -> None:
        lines = block(INITIAL)
        self.assertEqual(lines[0], BEGIN)
        self.assertEqual(lines[-1], END)
        joined = "\n".join(lines)
        self.assertNotIn("Nyaruko", joined)
        self.assertNotIn("奈亚子", joined)
        self.assertIn("航海王", joined)

    def test_merge_inserts_before_remote_identifiers(self) -> None:
        words = ["user_rule_1", "#========以下识别词由 RemoteIdentifiers 插件添加========#", "remote_rule_1"]
        merged = merge(words, INITIAL)
        self.assertEqual(merged[0], "user_rule_1")
        self.assertEqual(merged[1], BEGIN)
        remote_idx = merged.index("#========以下识别词由 RemoteIdentifiers 插件添加========#")
        self.assertEqual(merged[remote_idx - 1], END)
        self.assertEqual(merged[-1], "remote_rule_1")

    def test_merge_appends_when_no_remote_marker(self) -> None:
        words = ["user_only_rule"]
        merged = merge(words, INITIAL)
        self.assertEqual(merged[0], "user_only_rule")
        self.assertEqual(merged[1], BEGIN)
        self.assertEqual(merged[-1], END)

    def test_merge_updates_existing_and_strip_restores(self) -> None:
        words = ["user_a", "# RemoteIdentifiers", "remote_b"]
        merged = merge(words, INITIAL)
        self.assertEqual(extract_managed_block(merged)[0], BEGIN)
        stripped = strip_managed_block(merged)
        self.assertEqual(stripped, words)

        extended = copy.deepcopy(INITIAL)
        extended["23"].append(1181)
        updated = merge(merged, extended)
        self.assertEqual(updated.count(BEGIN), 1)
        self.assertEqual(updated.count(END), 1)
        self.assertIn("1181", "\n".join(updated))
        self.assertEqual(strip_managed_block(updated), words)

    def test_summarize_op_diff(self) -> None:
        extended = copy.deepcopy(INITIAL)
        extended["23"].extend([1181, 1182])
        self.assertEqual(summarize_op_diff(INITIAL, INITIAL), "无变化")
        self.assertIn("S23: 1180 -> 1182 (+2)", summarize_op_diff(INITIAL, extended))


if __name__ == "__main__":
    unittest.main()
