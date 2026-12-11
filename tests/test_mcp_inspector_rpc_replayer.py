import contextlib
import io
import json
import os
import tempfile
import unittest
from mcp_inspector_rpc_replayer import (
    DriftSeverity,
    ReplayError,
    RpcReplayer,
    RpcTranscriptRecorder,
)
from mcp_inspector_rpc_replayer.cli import main


class TestMcpInspectorRpcReplayer(unittest.TestCase):
    def test_correlates_interleaved_async_jsonrpc_messages(self):
        msgs = [
            {"jsonrpc": "2.0", "id": "a", "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": "b", "method": "resources/read", "params": {"uri": "file://x"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": "b", "result": {"contents": [{"text": "hi"}]}, "latency_ms": 12.0},
            {"jsonrpc": "2.0", "id": "a", "result": {"tools": [{"name": "grep"}]}, "latency_ms": 20.0},
        ]
        ex = RpcTranscriptRecorder.from_messages(msgs)
        self.assertEqual([e.exchange_id for e in ex], ["a", "b", "notif-3"])
        self.assertEqual(ex[1].response_result["contents"][0]["text"], "hi")
        self.assertTrue(ex[2].is_notification)

    def test_ignores_volatile_fields_and_allows_additive_info_fields(self):
        base = RpcTranscriptRecorder.from_messages([
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}},
            {"jsonrpc": "2.0", "id": 1, "result": {"ok": True, "requestId": "req-1"}, "latency_ms": 10.0},
        ])
        replayer = RpcReplayer(ignore_fields={"requestId"})
        report = replayer.replay_with_handler(
            base,
            lambda _m, _p: ({"ok": True, "requestId": "req-999", "cached": True}, None, 15.0),
        )
        self.assertTrue(report.passed)
        self.assertEqual(report.breaking_drifts, 0)
        self.assertEqual(report.info_drifts, 1)

    def test_detects_breaking_schema_drift_and_error_flip(self):
        base = RpcTranscriptRecorder.from_messages([
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}},
            {"jsonrpc": "2.0", "id": 1, "result": {"items": [{"id": 1, "name": "a"}]}, "latency_ms": 10.0},
            {"jsonrpc": "2.0", "id": 2, "method": "resources/read", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "result": {"text": "ok"}, "latency_ms": 10.0},
        ])
        replayer = RpcReplayer()
        report = replayer.replay_with_handler(
            base,
            lambda m, _p: (
                ({"items": [{"id": "wrong-type"}]}, None, 12.0)
                if m == "tools/call"
                else (None, {"code": -32602, "message": "not found"}, 12.0)
            ),
        )
        self.assertFalse(report.passed)
        self.assertGreaterEqual(report.breaking_drifts, 2)

    def test_flags_latency_budget_overrun(self):
        base = RpcTranscriptRecorder.from_messages([
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}},
            {"jsonrpc": "2.0", "id": 1, "result": {"ok": True}, "latency_ms": 5.0},
        ])
        replayer = RpcReplayer(default_latency_budget_ms=100.0, method_budgets_ms={"tools/call": 20.0})
        report = replayer.replay_with_handler(base, lambda _m, _p: ({"ok": True}, None, 45.0))
        self.assertFalse(report.passed)
        self.assertEqual(report.latency_violations, 1)

    def test_rejects_malformed_or_unanswered_transcripts(self):
        with self.assertRaises(ReplayError):
            RpcTranscriptRecorder.from_messages([{"jsonrpc": "1.0", "id": 1, "method": "ping"}])
        with self.assertRaises(ReplayError):
            RpcTranscriptRecorder.from_messages([{"jsonrpc": "2.0", "id": 9, "method": "ping"}])
        with self.assertRaises(ReplayError):
            RpcTranscriptRecorder.from_messages([{"jsonrpc": "2.0", "id": 9, "result": {}}])

    def test_cli_demo_and_transcript_comparison_mode(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(buf.getvalue())["passed"])

        base = [
            {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}},
            {"jsonrpc": "2.0", "id": 1, "result": {"status": "ok"}, "latency_ms": 5.0},
        ]
        cand = [
            {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}},
            {"jsonrpc": "2.0", "id": 1, "result": {"status": 500}, "latency_ms": 5.0},
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fb:
            json.dump(base, fb)
            p_base = fb.name
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fc:
            json.dump(cand, fc)
            p_cand = fc.name
        try:
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = main(["--baseline", p_base, "--candidate", p_cand])
            self.assertEqual(rc2, 1)
            self.assertEqual(json.loads(buf2.getvalue())["breaking_drifts"], 1)
        finally:
            os.unlink(p_base)
            os.unlink(p_cand)


if __name__ == "__main__":
    unittest.main()
