"""Tool-layer tests with a fake MCP: no Docker, no OpenAI. They pin the safety properties."""
import json

from app.tools import Tools, summarize_trace


class FakeMcp:
    def __init__(self, reply="{}"):
        self.calls, self.reply = [], reply

    def call(self, tool, arguments):
        self.calls.append((tool, arguments))
        return self.reply


def test_alerts_only_ever_list():
    m = FakeMcp("[]")
    Tools(m).run("active_alerts", {"operation": "delete", "rule_uid": "x"})   # extra args must not leak through
    assert m.calls == [("alerting_manage_rules", {"operation": "list", "limit": 50})] or \
           m.calls == []   # a TypeError on the unexpected argument is also safe


def test_unknown_tool_is_refused():
    m = FakeMcp()
    assert "unknown tool" in Tools(m).run("grafana_api_request", {"method": "DELETE", "endpoint": "/api/org"})
    assert m.calls == []


def test_trace_id_is_validated_before_any_call():
    m = FakeMcp()
    out = Tools(m).run("tempo_trace", {"trace_id": "../../api/admin/users"})
    assert "invalid trace_id" in out and m.calls == []


def test_tempo_endpoints_are_fixed_read_only_gets():
    m = FakeMcp(json.dumps({"data": {"traces": []}}))
    t = Tools(m)
    t.run("tempo_search", {"traceql": '{ span.refund.required = "true" }'})
    t.run("tempo_trace", {"trace_id": "05c91b67092da1f67bd1bd828ed01309"})
    for tool, args in m.calls:
        assert tool == "grafana_api_request" and args["method"] == "GET"
        assert args["endpoint"].startswith("/api/datasources/proxy/uid/tempo/api/")


def test_limits_are_clamped():
    m = FakeMcp(json.dumps({"data": []}))
    Tools(m).run("loki_logs", {"logql": "{service_name=\"x\"}", "limit": 100000, "minutes": 999999})
    args = m.calls[0][1]
    assert args["limit"] <= 30 and args["startRfc3339"] == "now-180m"
    Tools(m).run("prometheus_query", {"expr": "up", "minutes": 99999})
    assert m.calls[-1][1]["startTime"] == "now-180m"


def test_tool_failure_is_returned_not_raised():
    class Boom(FakeMcp):
        def call(self, tool, arguments):
            raise RuntimeError("grafana down")
    assert "failed" in Tools(Boom()).run("active_alerts", {})


def test_trace_summary_shows_failing_hop():
    def span(name, start, end, err=False, attrs=None):
        return {"name": name, "startTimeUnixNano": str(int(start * 1e9)), "endTimeUnixNano": str(int(end * 1e9)),
                "status": {"code": 2 if err else 0},
                "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in (attrs or {}).items()]}
    trace = {"batches": [
        {"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "payment-service"}}]},
         "scopeSpans": [{"spans": [span("POST /api/v1/payments", 0, 5.04, True)]}]},
        {"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "mock-gateway"}}]},
         "scopeSpans": [{"spans": [span("POST /charge", 0.05, 10.05, False, {"gateway.mode": "slow"})]}]}]}
    out = summarize_trace(json.dumps(trace))
    assert "payment-service" in out and "ERROR" in out and "slow" in out
