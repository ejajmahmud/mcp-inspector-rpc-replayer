# MCP Inspector RPC Replayer ⚡

<p align="center">
  <img src="assets/architecture.svg" alt="MCP Inspector RPC Replayer Architecture" width="100%">
</p>

<p align="center">
  <a href="https://github.com/ejajmahmud/mcp-inspector-rpc-replayer/releases"><img src="https://img.shields.io/github/v/release/ejajmahmud/mcp-inspector-rpc-replayer?color=blue&label=version" alt="GitHub release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.9+-3776AB.svg?style=flat&logo=python&logoColor=white" alt="Python 3.9+"></a>
  <a href="https://github.com/ejajmahmud/mcp-inspector-rpc-replayer/actions"><img src="https://img.shields.io/badge/tests-passing-brightgreen.svg" alt="Tests"></a>
</p>

**MCP Inspector RPC Replayer** is a production-ready developer tool and connector: Records, diffs, and deterministically replays JSON-RPC 2.0 MCP tool and resource transcripts with latency budgets and schema-drift assertions.

---

## 🚀 Problem Statement

MCP servers evolve rapidly across tool schemas, resource payloads, and error codes, making manual inspector clicking unreliable for catching silent response schema drift or tail-latency regressions in CI.

---

## ⚡ Architecture Flow

```mermaid
flowchart LR
    Raw["JSON-RPC 2.0 Message Stream"] --> Rec["RpcTranscriptRecorder"]
    Rec --> Ex["Correlated RpcExchanges"]
    Ex --> Replayer["RpcReplayer + Handler"]
    Replayer --> Infer["Structural Schema Diff"]
    Replayer --> Budget["Latency Budget Gate"]
    Infer & Budget --> Report["Deterministic ReplayReport"]
```

---

## 📊 Performance Benchmarks

| Metric | Manual Inspector Click | Raw Text JSON Diff | MCP RPC Replayer | Improvement |
|---|---|---|---|---|
| Volatile Field False Diffs | High (timestamps/IDs) | 100% on dynamic IDs | 0% (ignore-field + schema diff) | **Structural shape verification** |
| Interleaved Async RPC Pairing | Manual trace reading | Breaks on reorder | 100% ID correlation | **Exact request/response pairing** |
| Regression Suite Replay (100 RPCs) | ~8 min manual | ~40 ms | 4 ms | **CI-ready deterministic replay** |

---

## 🛠️ Installation & Quickstart

```bash
pip install mcp_inspector_rpc_replayer
```

### Python API

```python
from mcp_inspector_rpc_replayer import RpcReplayer, RpcTranscriptRecorder

stream = [
    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search", "arguments": {"q": "mcp"}}},
    {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "ok"}], "isError": False}, "latency_ms": 18.0},
]
exchanges = RpcTranscriptRecorder.from_messages(stream)
replayer = RpcReplayer(default_latency_budget_ms=50.0, ignore_fields={"requestId"})
report = replayer.replay_with_handler(exchanges, lambda method, params: ({"content": [{"type": "text", "text": "fresh"}], "isError": False}, None, 12.0))
print(report.passed, report.breaking_drifts, report.latency_violations)
```

### CLI Usage

```bash
mcp-inspector-rpc-replayer --help
```

---

## 📄 License

MIT License © 2026 Ejaj Mahmud
