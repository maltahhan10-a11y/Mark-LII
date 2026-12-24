"""Phase 3c: the unified tool-risk policy (core/tool_policy.py).

The policy is a permission layer, not a tool: it classifies a call, checks an
agent's permissions against it, and redacts arguments for logging. These tests
pin that contract and the parity with main.TOOL_DECLARATIONS -- parsed with
ast, never imported (main.py is heavy and pulls in the whole world).
"""
import ast
from pathlib import Path

from core import tool_policy as policy

ROOT = Path(__file__).resolve().parent.parent


def _declared_tool_names() -> list[str]:
    """The `name` values of main.TOOL_DECLARATIONS, from its AST only."""
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if (isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "TOOL_DECLARATIONS"
                        for t in node.targets)):
            names = []
            for elt in node.value.elts:
                if not isinstance(elt, ast.Dict):
                    continue
                for key, value in zip(elt.keys, elt.values):
                    if (isinstance(key, ast.Constant) and key.value == "name"
                            and isinstance(value, ast.Constant)):
                        names.append(value.value)
            return names
    raise AssertionError("TOOL_DECLARATIONS not found in main.py")


def _agent(max_risk="MONITORED", can_write=False, can_execute=False,
           can_network=True, requires_approval_for=(), granted=None) -> dict:
    return {
        "permissions": {
            "max_risk": max_risk,
            "can_write": can_write,
            "can_execute": can_execute,
            "can_network": can_network,
            "requires_approval_for": list(requires_approval_for),
        },
        "tools": [{"name": n, "risk": "SAFE", "granted": ok}
                  for n, ok in (granted or {}).items()],
    }


def _rank(level: str) -> int:
    return policy.LEVELS.index(level)


# -- the table ---------------------------------------------------------------

def test_default_risk_covers_every_declared_tool():
    declared = _declared_tool_names()
    missing = sorted(set(declared) - set(policy.DEFAULT_RISK))
    assert not missing, (
        f"tools in main.TOOL_DECLARATIONS with no DEFAULT_RISK entry: {missing}")
    assert len(declared) == len(set(declared)), "duplicate tool name in main.py"
    assert all(level in policy.LEVELS for level in policy.DEFAULT_RISK.values())


def test_reads_are_safe_and_irreversible_defaults_are_approval():
    for tool in ("web_search", "system_status", "weather_report",
                 "recall_memory", "journal", "highlight"):
        assert policy.DEFAULT_RISK[tool] == "SAFE", tool
    assert policy.DEFAULT_RISK["send_message"] == "APPROVAL"
    assert policy.DEFAULT_RISK["shutdown_jarvis"] == "APPROVAL"


# -- arg-aware escalation ----------------------------------------------------

def test_escalations_raise_for_the_sensitive_actions():
    assert policy.risk_of("file_controller", {"action": "delete"}) == "APPROVAL"
    assert policy.risk_of("file_controller", {"action": "organize"}) == "APPROVAL"
    assert policy.risk_of("computer_settings", {"action": "shutdown"}) == "APPROVAL"
    assert policy.risk_of("computer_settings", {"action": "restart"}) == "APPROVAL"
    assert policy.risk_of("self_dev", {"action": "apply"}) == "APPROVAL"
    assert policy.risk_of("guardian", {"action": "unlock"}) == "APPROVAL"
    # harmless actions keep the tool's default
    assert policy.risk_of("file_controller", {"action": "read"}) == "MONITORED"
    assert policy.risk_of("computer_settings", {"action": "volume_up"}) == "MONITORED"
    # case/whitespace cannot smuggle an action past a rule
    assert policy.risk_of("file_controller", {"action": " DELETE "}) == "APPROVAL"


def test_escalation_never_lowers_risk():
    cases = [None, {}, {"action": "do"}, {"action": "do", "approved": True},
             {"action": "shutdown"}, {"action": "delete"}]
    for tool, arg, values, _level in policy.ESCALATIONS:
        for value in (values or ("anything",)):
            cases.append({arg: value})
    for tool, base in policy.DEFAULT_RISK.items():
        for args in cases:
            assert _rank(policy.risk_of(tool, args)) >= _rank(base), (tool, args)


def test_screen_agent_takeover_needs_approval_unless_approved():
    assert policy.risk_of("screen_agent", {"action": "do"}) == "APPROVAL"
    assert policy.risk_of("screen_agent", {"action": "do", "approved": True}) == "MONITORED"
    assert policy.risk_of("screen_agent", {"action": "analyze"}) == "MONITORED"


# -- check(): deny wins ------------------------------------------------------

def test_blocked_is_denied_for_every_agent(monkeypatch):
    monkeypatch.setitem(policy.DEFAULT_RISK, "web_search", "BLOCKED")
    agent = _agent(max_risk="BLOCKED", can_network=True)
    allowed, reason = policy.check(agent, "web_search")
    assert allowed is False
    assert "blocked" in reason.lower()


def test_max_risk_cap_refuses_higher_risk_tool():
    allowed, reason = policy.check(_agent(max_risk="SAFE"), "browser_control")
    assert allowed is False
    assert "MONITORED" in reason


def test_approval_needs_requires_approval_for():
    may_ask = _agent(max_risk="APPROVAL", requires_approval_for=["send_message"])
    allowed, reason = policy.check(may_ask, "send_message")
    assert allowed is False
    assert reason == "approval required for send_message"
    assert policy.needs_approval(may_ask, "send_message") is True

    may_not_ask = _agent(max_risk="APPROVAL")
    allowed, reason = policy.check(may_not_ask, "send_message")
    assert allowed is False
    assert "approval" in reason.lower()
    assert policy.needs_approval(may_not_ask, "send_message") is False


def test_ungranted_tool_denied_even_when_risk_allows():
    agent = _agent(max_risk="SAFE", granted={"web_search": False})
    allowed, reason = policy.check(agent, "web_search")
    assert allowed is False
    assert "granted" in reason
    # granted=true is not a denial
    assert policy.check(_agent(max_risk="SAFE", granted={"web_search": True}),
                        "web_search")[0] is True


def test_can_execute_gate_blocks_running_code():
    agent = _agent(max_risk="MONITORED", can_execute=False)
    allowed, reason = policy.check(agent, "code_helper", {"action": "run"})
    assert allowed is False
    assert "execute" in reason
    # explaining code is not executing it
    assert policy.check(agent, "code_helper", {"action": "explain"})[0] is True
    assert policy.check(_agent(max_risk="MONITORED", can_execute=True),
                        "code_helper", {"action": "run"})[0] is True


def test_can_network_gate_blocks_network_tools():
    agent = _agent(max_risk="SAFE", can_network=False)
    allowed, reason = policy.check(agent, "web_search")
    assert allowed is False
    assert "network" in reason
    assert policy.check(_agent(max_risk="SAFE", can_network=True),
                        "web_search")[0] is True


def test_can_write_gate_blocks_file_writes():
    agent = _agent(max_risk="MONITORED", can_write=False)
    allowed, reason = policy.check(agent, "file_controller",
                                   {"action": "create_file"})
    assert allowed is False
    assert "write" in reason
    assert policy.check(_agent(max_risk="MONITORED", can_write=True),
                        "file_controller", {"action": "create_file"})[0] is True


def test_missing_permissions_fail_closed():
    allowed, reason = policy.check({}, "web_search")
    assert allowed is False
    assert "network" in reason
    # a purely local read still works with no permissions at all
    assert policy.check({}, "system_status")[0] is True


# -- unknown tools -----------------------------------------------------------

def test_unknown_tool_defaults_to_approval_and_is_reported(monkeypatch):
    monkeypatch.setattr(policy, "_unknown_seen", set())
    assert policy.risk_of("quantum_teleporter") == "APPROVAL"
    assert "quantum_teleporter" in policy.unknown_tools()
    assert policy.unknown_tools(["web_search", "quantum_teleporter"]) == [
        "quantum_teleporter"]


# -- argument redaction ------------------------------------------------------

def test_redact_args_masks_secrets_and_truncates():
    long_text = "x" * 500
    out = policy.redact_args({
        "api_key": "sk-live-123",
        "password": "hunter2",
        "access_token": "tok",
        "query": long_text,
        "action": "read",
        "count": 3,
        "options": {"secret": "nested"},
    })
    assert out["api_key"] == "***REDACTED***"
    assert out["password"] == "***REDACTED***"
    assert out["access_token"] == "***REDACTED***"
    assert out["options"]["secret"] == "***REDACTED***"
    assert out["query"].startswith("x" * policy.MAX_ARG_LEN)
    assert len(out["query"]) < len(long_text)
    assert "500 chars" in out["query"]
    assert out["action"] == "read" and out["count"] == 3
    assert policy.redact_args(None) == {}


# -- describe ----------------------------------------------------------------

def test_describe_is_a_readable_table():
    text = policy.describe()
    assert "file_controller" in text
    assert "send_message" in text
    for level in policy.LEVELS:
        assert level in text
    assert "screen_agent.action=do" in text
