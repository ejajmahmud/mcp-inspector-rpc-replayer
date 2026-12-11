"""Core JSON-RPC 2.0 MCP transcript correlation, structural schema diff, and replay engine."""
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple


class ReplayError(ValueError):
    """Raised when a JSON-RPC transcript or exchange stream is malformed."""


class DriftSeverity(str, Enum):
    NONE = "none"
    INFO = "info"
    BREAKING = "breaking"


@dataclass
class RpcExchange:
    """Paired JSON-RPC 2.0 request and response exchange."""

    exchange_id: str
    method: str
    request_params: Dict[str, Any] = field(default_factory=dict)
    response_result: Any = None
    response_error: Optional[Dict[str, Any]] = None
    latency_ms: float = 0.0
    is_notification: bool = False


@dataclass
class SchemaDriftFinding:
    """Single structural or type drift detected between baseline and candidate response."""

    exchange_id: str
    method: str
    path: str
    severity: DriftSeverity
    expected_type: str
    actual_type: str
    detail: str


@dataclass
class ReplayAssertion:
    """Outcome of replaying or comparing one MCP JSON-RPC exchange."""

    exchange_id: str
    method: str
    matched: bool
    status_match: bool
    latency_ok: bool
    latency_ms: float
    budget_ms: float
    drift_findings: List[SchemaDriftFinding] = field(default_factory=list)


@dataclass
class ReplayReport:
    """Aggregated replay verification report across an MCP transcript."""

    passed: bool
    total_exchanges: int
    matched_exchanges: int
    breaking_drifts: int
    info_drifts: int
    latency_violations: int
    assertions: List[ReplayAssertion] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "total_exchanges": self.total_exchanges,
            "matched_exchanges": self.matched_exchanges,
            "breaking_drifts": self.breaking_drifts,
            "info_drifts": self.info_drifts,
            "latency_violations": self.latency_violations,
            "assertions": [
                {
                    "exchange_id": a.exchange_id,
                    "method": a.method,
                    "matched": a.matched,
                    "status_match": a.status_match,
                    "latency_ok": a.latency_ok,
                    "latency_ms": round(a.latency_ms, 2),
                    "budget_ms": round(a.budget_ms, 2),
                    "drift_findings": [
                        {
                            "path": d.path,
                            "severity": d.severity.value,
                            "expected_type": d.expected_type,
                            "actual_type": d.actual_type,
                            "detail": d.detail,
                        }
                        for d in a.drift_findings
                    ],
                }
                for a in self.assertions
            ],
        }


def infer_structural_schema(value: Any, ignore_fields: Optional[Set[str]] = None) -> Dict[str, Any]:
    """Infer a canonical structural JSON schema from a Python JSON value."""
    ignored = ignore_fields or set()
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if isinstance(value, list):
        item_schemas = [infer_structural_schema(item, ignored) for item in value]
        if not item_schemas:
            return {"type": "array", "items": None}
        # Merge object/primitive shapes deterministically across elements.
        first = item_schemas[0]
        if all(s.get("type") == first.get("type") for s in item_schemas):
            if first.get("type") == "object":
                merged_props: Dict[str, Any] = {}
                for s in item_schemas:
                    for k, v in s.get("properties", {}).items():
                        merged_props.setdefault(k, v)
                return {"type": "array", "items": {"type": "object", "properties": merged_props}}
            return {"type": "array", "items": first}
        types = sorted({str(s.get("type")) for s in item_schemas})
        return {"type": "array", "items": {"type": "|".join(types)}}
    if isinstance(value, dict):
        props: Dict[str, Any] = {}
        for k in sorted(value.keys()):
            if k in ignored:
                continue
            props[str(k)] = infer_structural_schema(value[k], ignored)
        return {"type": "object", "properties": props}
    return {"type": type(value).__name__}


def _compatible_types(expected_t: str, actual_t: str) -> bool:
    if expected_t == actual_t:
        return True
    if expected_t == "number" and actual_t == "integer":
        return True
    return False


def diff_structural_schemas(
    expected_schema: Dict[str, Any],
    actual_schema: Dict[str, Any],
    exchange_id: str,
    method: str,
    path: str = "$",
) -> List[SchemaDriftFinding]:
    """Compare two structural schemas and emit INFO or BREAKING drift findings."""
    findings: List[SchemaDriftFinding] = []
    exp_t = str(expected_schema.get("type", "unknown"))
    act_t = str(actual_schema.get("type", "unknown"))

    if not _compatible_types(exp_t, act_t):
        findings.append(SchemaDriftFinding(
            exchange_id=exchange_id,
            method=method,
            path=path,
            severity=DriftSeverity.BREAKING,
            expected_type=exp_t,
            actual_type=act_t,
            detail=f"Type changed from '{exp_t}' to '{act_t}' at {path}",
        ))
        return findings

    if exp_t == "object":
        exp_props: Dict[str, Any] = expected_schema.get("properties", {})
        act_props: Dict[str, Any] = actual_schema.get("properties", {})
        for key in sorted(exp_props.keys()):
            if key not in act_props:
                findings.append(SchemaDriftFinding(
                    exchange_id=exchange_id,
                    method=method,
                    path=f"{path}.{key}",
                    severity=DriftSeverity.BREAKING,
                    expected_type=str(exp_props[key].get("type")),
                    actual_type="missing",
                    detail=f"Expected field '{key}' missing in candidate response",
                ))
            else:
                findings.extend(
                    diff_structural_schemas(
                        exp_props[key],
                        act_props[key],
                        exchange_id,
                        method,
                        f"{path}.{key}",
                    )
                )
        for key in sorted(act_props.keys()):
            if key not in exp_props:
                findings.append(SchemaDriftFinding(
                    exchange_id=exchange_id,
                    method=method,
                    path=f"{path}.{key}",
                    severity=DriftSeverity.INFO,
                    expected_type="absent",
                    actual_type=str(act_props[key].get("type")),
                    detail=f"New optional field '{key}' added at {path}",
                ))
    elif exp_t == "array":
        exp_items = expected_schema.get("items")
        act_items = actual_schema.get("items")
        if exp_items is not None and act_items is not None:
            findings.extend(
                diff_structural_schemas(
                    exp_items,
                    act_items,
                    exchange_id,
                    method,
                    f"{path}[]",
                )
            )
    return findings


class RpcTranscriptRecorder:
    """Correlates raw JSON-RPC 2.0 messages into deterministic RpcExchange sequences."""

    @staticmethod
    def from_messages(messages: Sequence[Dict[str, Any]]) -> List[RpcExchange]:
        pending_reqs: Dict[str, Tuple[int, Dict[str, Any]]] = {}
        exchanges: List[Optional[RpcExchange]] = []

        for msg in messages:
            if msg.get("jsonrpc") != "2.0":
                raise ReplayError("Every message must specify jsonrpc='2.0'")

            if "method" in msg:
                method = str(msg["method"])
                params = dict(msg.get("params") or {})
                if "id" not in msg or msg["id"] is None:
                    exchanges.append(RpcExchange(
                        exchange_id=f"notif-{len(exchanges) + 1}",
                        method=method,
                        request_params=params,
                        latency_ms=float(msg.get("latency_ms", 0.0)),
                        is_notification=True,
                    ))
                else:
                    rpc_id = str(msg["id"])
                    if rpc_id in pending_reqs:
                        raise ReplayError(f"Duplicate inflight JSON-RPC id '{rpc_id}'")
                    slot = len(exchanges)
                    exchanges.append(None)
                    pending_reqs[rpc_id] = (slot, msg)
            elif "id" in msg:
                rpc_id = str(msg["id"])
                if rpc_id not in pending_reqs:
                    raise ReplayError(f"Response received for unknown JSON-RPC id '{rpc_id}'")
                slot, req = pending_reqs.pop(rpc_id)
                lat = float(msg.get("latency_ms", req.get("latency_ms", 0.0)))
                exchanges[slot] = RpcExchange(
                    exchange_id=rpc_id,
                    method=str(req["method"]),
                    request_params=dict(req.get("params") or {}),
                    response_result=msg.get("result"),
                    response_error=msg.get("error"),
                    latency_ms=lat,
                    is_notification=False,
                )
            else:
                raise ReplayError("Message must contain either 'method' or response 'id'")

        if pending_reqs:
            missing_ids = ", ".join(sorted(pending_reqs.keys()))
            raise ReplayError(f"Unanswered JSON-RPC request(s): {missing_ids}")

        return [ex for ex in exchanges if ex is not None]


RpcHandler = Callable[[str, Dict[str, Any]], Tuple[Any, Optional[Dict[str, Any]], float]]


class RpcReplayer:
    """Replays baseline MCP transcripts against handlers or candidate transcripts."""

    def __init__(
        self,
        default_latency_budget_ms: float = 250.0,
        method_budgets_ms: Optional[Dict[str, float]] = None,
        ignore_fields: Optional[Set[str]] = None,
        fail_on_info_drift: bool = False,
    ) -> None:
        if default_latency_budget_ms <= 0:
            raise ReplayError("default_latency_budget_ms must be positive")
        self.default_latency_budget_ms = default_latency_budget_ms
        self.method_budgets_ms = dict(method_budgets_ms or {})
        self.ignore_fields = set(ignore_fields or set())
        self.fail_on_info_drift = fail_on_info_drift

    def _compare_pair(
        self,
        baseline: RpcExchange,
        cand_result: Any,
        cand_error: Optional[Dict[str, Any]],
        cand_latency_ms: float,
    ) -> ReplayAssertion:
        budget = self.method_budgets_ms.get(baseline.method, self.default_latency_budget_ms)
        latency_ok = cand_latency_ms <= budget
        findings: List[SchemaDriftFinding] = []

        if baseline.is_notification:
            return ReplayAssertion(
                exchange_id=baseline.exchange_id,
                method=baseline.method,
                matched=latency_ok,
                status_match=True,
                latency_ok=latency_ok,
                latency_ms=cand_latency_ms,
                budget_ms=budget,
                drift_findings=[],
            )

        base_is_err = baseline.response_error is not None
        cand_is_err = cand_error is not None
        status_match = base_is_err == cand_is_err

        if not status_match:
            findings.append(SchemaDriftFinding(
                exchange_id=baseline.exchange_id,
                method=baseline.method,
                path="$",
                severity=DriftSeverity.BREAKING,
                expected_type="error" if base_is_err else "result",
                actual_type="error" if cand_is_err else "result",
                detail="Response status flipped between result and error",
            ))
        elif base_is_err:
            exp_code = (baseline.response_error or {}).get("code")
            act_code = (cand_error or {}).get("code")
            if exp_code != act_code:
                findings.append(SchemaDriftFinding(
                    exchange_id=baseline.exchange_id,
                    method=baseline.method,
                    path="$.error.code",
                    severity=DriftSeverity.BREAKING,
                    expected_type=str(exp_code),
                    actual_type=str(act_code),
                    detail=f"JSON-RPC error code changed from {exp_code} to {act_code}",
                ))
        else:
            exp_schema = infer_structural_schema(baseline.response_result, self.ignore_fields)
            act_schema = infer_structural_schema(cand_result, self.ignore_fields)
            findings.extend(
                diff_structural_schemas(
                    exp_schema, act_schema, baseline.exchange_id, baseline.method
                )
            )

        has_breaking = any(f.severity == DriftSeverity.BREAKING for f in findings)
        has_info = any(f.severity == DriftSeverity.INFO for f in findings)
        matched = status_match and latency_ok and not has_breaking and not (self.fail_on_info_drift and has_info)
        return ReplayAssertion(
            exchange_id=baseline.exchange_id,
            method=baseline.method,
            matched=matched,
            status_match=status_match,
            latency_ok=latency_ok,
            latency_ms=cand_latency_ms,
            budget_ms=budget,
            drift_findings=findings,
        )

    def replay_with_handler(
        self, baseline: Sequence[RpcExchange], handler: RpcHandler
    ) -> ReplayReport:
        assertions: List[ReplayAssertion] = []
        for ex in baseline:
            if ex.is_notification:
                handler(ex.method, ex.request_params)
                assertions.append(self._compare_pair(ex, None, None, ex.latency_ms))
            else:
                res, err, lat = handler(ex.method, ex.request_params)
                assertions.append(self._compare_pair(ex, res, err, lat))
        return self._summarize(assertions)

    def compare_transcripts(
        self, baseline: Sequence[RpcExchange], candidate: Sequence[RpcExchange]
    ) -> ReplayReport:
        if len(baseline) != len(candidate):
            raise ReplayError(
                f"Transcript length mismatch: baseline={len(baseline)} vs candidate={len(candidate)}"
            )
        assertions: List[ReplayAssertion] = []
        for b_ex, c_ex in zip(baseline, candidate):
            if b_ex.method != c_ex.method:
                raise ReplayError(
                    f"Method mismatch at exchange {b_ex.exchange_id}: {b_ex.method} != {c_ex.method}"
                )
            assertions.append(
                self._compare_pair(b_ex, c_ex.response_result, c_ex.response_error, c_ex.latency_ms)
            )
        return self._summarize(assertions)

    @staticmethod
    def _summarize(assertions: List[ReplayAssertion]) -> ReplayReport:
        matched = sum(1 for a in assertions if a.matched)
        breaking = sum(
            1 for a in assertions for d in a.drift_findings if d.severity == DriftSeverity.BREAKING
        )
        info = sum(
            1 for a in assertions for d in a.drift_findings if d.severity == DriftSeverity.INFO
        )
        lat_viol = sum(1 for a in assertions if not a.latency_ok)
        passed = matched == len(assertions)
        return ReplayReport(
            passed=passed,
            total_exchanges=len(assertions),
            matched_exchanges=matched,
            breaking_drifts=breaking,
            info_drifts=info,
            latency_violations=lat_viol,
            assertions=assertions,
        )
