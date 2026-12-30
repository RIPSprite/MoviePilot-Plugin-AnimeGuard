"""End-to-end unit tests for Audit helpers, safe rollback, and AnimeGuard plugin class."""

from __future__ import annotations

import copy
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from plugins.animeguard.audit import (
    check_and_consume_allow_once,
    compute_safe_rollback,
    make_snapshot,
)
from plugins.animeguard.initial import INITIAL
from plugins.animeguard.opmap import BEGIN, END, merge


def _install_fake_moviepilot_modules() -> None:
    """Install minimal stub app.* modules so plugins.animeguard.__init__ can be imported."""
    app_mod = types.ModuleType("app")
    plugins_mod = types.ModuleType("app.plugins")
    schemas_mod = types.ModuleType("app.schemas")
    types_mod = types.ModuleType("app.schemas.types")
    sdk_mod = types.ModuleType("app.sdk")
    events_mod = types.ModuleType("app.sdk.events")
    config_mod = types.ModuleType("app.sdk.config")
    logging_mod = types.ModuleType("app.sdk.logging")

    class _FakePluginBase:
        def __init__(self) -> None:
            self._store: dict = {}
            self._config: dict = {}
            self.messages: list = []

        def get_data(self, key: str):
            return copy.deepcopy(self._store.get(key))

        def save_data(self, key: str, value) -> None:
            self._store[key] = copy.deepcopy(value)

        def update_config(self, cfg: dict) -> None:
            self._config = copy.deepcopy(cfg)

        def post_message(self, title: str = "", text: str = "", **kwargs) -> None:
            self.messages.append({"title": title, "text": text})

    class _FakeEventManager:
        def register(self, _event_type):
            def decorator(fn):
                return fn
            return decorator

    class _FakeChainEventType:
        TransferIntercept = "transfer.intercept"

    class _FakeSettings:
        API_TOKEN = "test-token"
        PORT = 3001

    class _FakeLogger:
        def info(self, msg): pass
        def warning(self, msg): pass
        def debug(self, msg): pass
        def error(self, msg): pass

    plugins_mod._PluginBase = _FakePluginBase
    types_mod.ChainEventType = _FakeChainEventType
    events_mod.eventmanager = _FakeEventManager()
    config_mod.settings = _FakeSettings()
    logging_mod.logger = _FakeLogger()

    sys.modules["app"] = app_mod
    sys.modules["app.plugins"] = plugins_mod
    sys.modules["app.schemas"] = schemas_mod
    sys.modules["app.schemas.types"] = types_mod
    sys.modules["app.sdk"] = sdk_mod
    sys.modules["app.sdk.events"] = events_mod
    sys.modules["app.sdk.config"] = config_mod
    sys.modules["app.sdk.logging"] = logging_mod


class _DummyEvent:
    def __init__(self, src: Path, target: Path, seasons=None, transfer_type: str = "link"):
        self.event_data = types.SimpleNamespace(
            cancel=False,
            source="",
            reason="",
            target_storage="local",
            transfer_type=transfer_type,
            fileitem=types.SimpleNamespace(path=str(src), storage="local"),
            target_path=str(target),
            mediainfo=types.SimpleNamespace(seasons=seasons or {}),
        )


class AuditAndPluginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _install_fake_moviepilot_modules()
        import importlib
        mod = importlib.import_module("plugins.animeguard")
        cls.plugin_mod = importlib.reload(mod)
        cls.AnimeGuard = cls.plugin_mod.AnimeGuard

    def test_safe_rollback_exact_and_managed_only(self) -> None:
        before = ["user_1", "# RemoteIdentifiers", "remote_v1"]
        after = merge(before, INITIAL)
        snap = make_snapshot(before, after, "init op block")

        # Exact rollback when untouched
        restored, mode, _ = compute_safe_rollback(after, snap)
        self.assertEqual(mode, "exact")
        self.assertEqual(restored, before)

        # Managed-only rollback when remote rules changed
        drifted = ["user_1"] + [x for x in after if x not in ("user_1", "# RemoteIdentifiers", "remote_v1")] + ["# RemoteIdentifiers", "remote_v2_new"]
        restored2, mode2, _ = compute_safe_rollback(drifted, snap)
        self.assertEqual(mode2, "managed_only")
        self.assertNotIn(BEGIN, restored2)
        self.assertNotIn(END, restored2)
        self.assertIn("remote_v2_new", restored2)
        self.assertIn("user_1", restored2)

    def test_allow_once_consumes_matching_inode_only(self) -> None:
        store = {"/dl/a.mkv": {"ino": 123, "created": 1000.0, "reason": "test"}}
        self.assertFalse(check_and_consume_allow_once(store, "/dl/a.mkv", 999, now=1010.0))
        self.assertIn("/dl/a.mkv", store)
        self.assertTrue(check_and_consume_allow_once(store, "/dl/a.mkv", 123, now=1010.0))
        self.assertNotIn("/dl/a.mkv", store)

    def test_plugin_dry_run_vs_live_intercept_and_allow_once(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dl = Path(td) / "dl"
            media = Path(td) / "media"
            dl.mkdir()
            media.mkdir()
            src = dl / "Show OVA 01.mkv"
            src.write_bytes(b"video")
            target = media / "Show {tmdbid=101}" / "Season 01" / "Show - S01E01.mkv"

            # Dry-run mode logs verdict without cancelling
            plugin = self.AnimeGuard()
            plugin.init_plugin({
                "enabled": True,
                "dry_run_only": True,
                "path_pairs": f"{dl} => {media}",
            })
            ev_dry = _DummyEvent(src, target, seasons={1: [1]})
            plugin.intercept(ev_dry)
            self.assertFalse(ev_dry.event_data.cancel)
            self.assertEqual(len(plugin.dry_run_results), 1)
            self.assertEqual(len(plugin.pending), 0)

            # Live mode cancels and queues pending
            plugin.init_plugin({
                "enabled": True,
                "dry_run_only": False,
                "auto_correct": False,
                "path_pairs": f"{dl} => {media}",
            })
            ev_live = _DummyEvent(src, target, seasons={1: [1]})
            plugin.intercept(ev_live)
            self.assertTrue(ev_live.event_data.cancel)
            self.assertEqual(ev_live.event_data.source, "AnimeGuard")
            self.assertIn(str(src), plugin.pending)

            # Grant allow_once via API, next intercept passes through once
            resp = plugin.api_allow_once(str(src))
            self.assertTrue(resp["success"])
            self.assertNotIn(str(src), plugin.pending)

            ev_pass = _DummyEvent(src, target, seasons={1: [1]})
            plugin.intercept(ev_pass)
            self.assertFalse(ev_pass.event_data.cancel)

            # Subsequent intercept blocks again because allow_once was consumed
            ev_block_again = _DummyEvent(src, target, seasons={1: [1]})
            plugin.intercept(ev_block_again)
            self.assertTrue(ev_block_again.event_data.cancel)

    def test_plugin_form_page_and_api_schema(self) -> None:
        plugin = self.AnimeGuard()
        plugin.init_plugin({"enabled": True, "dry_run_only": True})
        form, model = plugin.get_form()
        self.assertIsInstance(form, list)
        self.assertIn("dry_run_only", model)
        self.assertIn("path_pairs", model)

        page = plugin.get_page()
        self.assertIsInstance(page, list)
        self.assertGreaterEqual(len(page), 4)

        apis = plugin.get_api()
        paths = {a["path"] for a in apis}
        for expected in [
            "/status",
            "/dry_run",
            "/dry_run_scan",
            "/retry_item",
            "/allow_once",
            "/dismiss_item",
            "/snapshot_identifiers",
            "/rollback_identifiers",
            "/remove_managed_identifiers",
        ]:
            self.assertIn(expected, paths)
        for api in apis:
            self.assertEqual(api["auth"], "bear")

        status = plugin.api_status()
        self.assertTrue(status["success"])
        self.assertEqual(status["data"]["version"], "2.0.0")

    def test_plugin_refresh_creates_snapshot_and_rollback_api(self) -> None:
        plugin = self.AnimeGuard()
        plugin.init_plugin({
            "enabled": True,
            "enable_one_piece_tracker": True,
            "sync_op_identifiers": True,
        })

        state = {
            "identifiers": ["user_rule", "# RemoteIdentifiers", "remote_v1"],
        }
        extended_s23 = INITIAL["23"] + [1181]

        def fake_call(path: str, body=None):
            if path.startswith("media/37854"):
                return {
                    "season_info": [
                        {"season_number": int(k), "episode_count": len(v) + (1 if k == "23" else 0)}
                        for k, v in INITIAL.items()
                    ]
                }
            if path == "tmdb/37854/23":
                return [{"episode_number": ep} for ep in extended_s23]
            if path == "system/identifiers" and body is None:
                return {"identifiers": list(state["identifiers"])}
            if path == "system/identifiers" and body is not None:
                if body.get("expected_identifiers") != state["identifiers"]:
                    raise RuntimeError("optimistic concurrency mismatch")
                state["identifiers"] = list(body["identifiers"])
                return {}
            raise AssertionError(f"Unexpected API call: {path}")

        with mock.patch.object(plugin, "_call", side_effect=fake_call):
            result = plugin.refresh()
            self.assertTrue(result["updated"])
            self.assertEqual(len(plugin.snapshots), 1)
            snap_id = plugin.snapshots[0]["id"]
            self.assertIn(BEGIN, state["identifiers"])

            # Simulate remote identifier drift, then rollback safely
            state["identifiers"].append("remote_v2")
            rb = plugin.api_rollback_identifiers(snap_id)
            self.assertTrue(rb["success"])
            self.assertEqual(rb["data"]["mode"], "managed_only")
            self.assertNotIn(BEGIN, state["identifiers"])
            self.assertIn("remote_v2", state["identifiers"])


if __name__ == "__main__":
    unittest.main()
