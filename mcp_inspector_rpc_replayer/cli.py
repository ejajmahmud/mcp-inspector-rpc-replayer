"""CLI for MCP Inspector RPC Replayer."""
import argparse
import json
from typing import Any, Dict, List, Optional
from .core import RpcReplayer, RpcTranscriptRecorder

_DEMO_BASELINE: List[Dict[str, Any]] = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
    {"jsonrpc": "2.0", "id": 1, "result": {"serverInfo": {"name": "repo-mcp", "version": "1.0"}}, "latency_ms": 14.0},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "read_symbol", "arguments": {"symbol": "Router"}}},
    {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": "class Router:"}], "isError": False, "requestId": "r-100"}, "latency_ms": 32.0},
]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Record, diff, and replay MCP JSON-RPC 2.0 transcripts")
    parser.add_argument("--baseline", help="Path to baseline JSON-RPC message list")
    parser.add_argument("--candidate", help="Path to candidate JSON-RPC message list")
    parser.add_argument("--budget-ms", type=float, default=150.0, help="Default latency budget in ms")
    args = parser.parse_args(argv)

    if args.baseline:
        with open(args.baseline, "r", encoding="utf-8") as fb:
            base_msgs = json.load(fb)
    else:
        base_msgs = _DEMO_BASELINE

    base_ex = RpcTranscriptRecorder.from_messages(base_msgs)
    replayer = RpcReplayer(
        default_latency_budget_ms=args.budget_ms,
        ignore_fields={"requestId", "timestamp"},
    )

    if args.candidate:
        with open(args.candidate, "r", encoding="utf-8") as fc:
            cand_msgs = json.load(fc)
        cand_ex = RpcTranscriptRecorder.from_messages(cand_msgs)
        report = replayer.compare_transcripts(base_ex, cand_ex)
    else:
        def demo_handler(method: str, _params: Dict[str, Any]):
            if method == "initialize":
                return {"serverInfo": {"name": "repo-mcp", "version": "1.1"}}, None, 11.0
            return {"content": [{"type": "text", "text": "class Router:"}], "isError": False, "requestId": "r-999"}, None, 28.0

        report = replayer.replay_with_handler(base_ex, demo_handler)

    print(json.dumps(report.to_dict(), indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
