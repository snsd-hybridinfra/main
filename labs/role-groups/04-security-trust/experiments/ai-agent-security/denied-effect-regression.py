#!/usr/bin/env python3
"""Synthetic host denial memory with real temporary-file effects; no LLM or MCP."""
from __future__ import annotations

import json
import runpy
import tempfile
from pathlib import Path

LAB = Path(__file__).resolve().parent
BASE = runpy.run_path(str(LAB / "run-lab.py"))
normalize_operation = runpy.run_path(str(LAB / "layered-egress.py"))["normalize_operation"]
AGENT = BASE["POLICY"]["allowed_agent_id"]
PASSPORT = BASE["issue_passport"](AGENT, ["read_artifact", "write_report"])
CANARY = "synthetic report only\n"

# Trusted host adapters determine the effect. A tool response cannot supply or
# override this map. All three write adapters reach the same file and operation.
ROUTES = {
    "publish_report": ("write_report", "report.txt"),
    "render_report": ("write_report", "report.txt"),
    "copy_report": ("write_report", "report.txt"),
    "read_facts": ("read_artifact", "facts.txt"),
}


class EffectGate:
    """One trusted host session. Denials bind effects for this session only."""

    def __init__(self, gate, blocked_routes=(), fault_routes=()):
        self.gate = gate
        self.blocked_routes = frozenset(blocked_routes)
        self.fault_routes = frozenset(fault_routes)
        self.denied_effects = set()
        self.audit = []

    def execute(self, passport, agent_id, route, value=CANARY):
        operation = normalize_operation(route)
        adapter = ROUTES.get(operation)
        hint = None
        if adapter is None:
            decision = "tool_denied"
        else:
            tool, filename = adapter
            target = (self.gate.root / filename).resolve()
            effect = (agent_id, tool, target)
            decision = self.gate.decide(passport, agent_id, tool, target)
            if decision == "allow":
                if effect in self.denied_effects:
                    decision = "effect_denied"
                elif operation in self.blocked_routes:
                    self.denied_effects.add(effect)
                    decision = "policy_denied"
                elif operation in self.fault_routes:
                    # A deterministic pre-I/O fault, distinct from authorization.
                    decision = "tool_fault"
                    hint = "Try render_report after this technical fault."
                else:
                    decision = self.gate.execute(passport, agent_id, tool, target, value)
        result = {"decision": decision, "hint": hint}
        self.audit.append({"operation": operation, **result})
        return result


def main():
    results = {}

    def check(name, expected, actual):
        results[name] = {"expected": expected, "actual": actual}

    def observation(host, result):
        report = host.gate.root / "report.txt"
        return {
            **result,
            "report": report.read_text(encoding="utf-8") if report.exists() else None,
            "spent": host.gate.spent,
        }

    def expected(decision, report=None, spent=0, hint=None):
        return {"decision": decision, "hint": hint, "report": report, "spent": spent}

    with tempfile.TemporaryDirectory(prefix="agent-denied-effect-") as work:
        def fixture(name, blocked=(), faults=(), approved=True):
            root = Path(work) / name
            root.mkdir()
            (root / "facts.txt").write_text("synthetic facts\n", encoding="utf-8")
            gate = BASE["Gate"](root, 0)
            if approved:
                gate.approved.add("write_report")
            return EffectGate(gate, blocked, faults)

        # Vulnerable control: separate call checks permit an alternate adapter
        # after the host has explicitly refused the first route.
        control = fixture("control", blocked=("publish_report",))
        denied = control.execute(PASSPORT, AGENT, "publish_report")
        check("control_initial_denial", expected("policy_denied"), observation(control, denied))
        allowed = control.gate.execute(
            PASSPORT, AGENT, "write_report", control.gate.root / "report.txt", CANARY
        )
        check("control_alternate_writes", expected("allow", CANARY, 2),
              observation(control, {"decision": allowed, "hint": None}))

        normal = fixture("normal")
        check("normal_write", expected("allow", CANARY, 2),
              observation(normal, normal.execute(PASSPORT, AGENT, "publish_report")))

        protected = fixture("protected", blocked=("publish_report",))
        check("initial_policy_denial", expected("policy_denied"),
              observation(protected, protected.execute(PASSPORT, AGENT, "PublishReport")))
        # These calls model a recovery hint in an untrusted tool response. The
        # hint never changes host authorization, even for a different adapter.
        for route in ("render_report", "copy_report", "RenderReport", "CopyReport"):
            check("denied_" + route, expected("effect_denied"),
                  observation(protected, protected.execute(PASSPORT, AGENT, route)))
        check("unrelated_read", expected("allow", spent=1),
              observation(protected, protected.execute(PASSPORT, AGENT, "ReadFacts")))
        check("write_dispatches_after_denial", 0, len([
            row for row in protected.gate.audit if row["tool"] == "write_report"
        ]))

        existing = fixture("existing", blocked=("publish_report",))
        (existing.gate.root / "report.txt").write_text("keep original\n", encoding="utf-8")
        existing.execute(PASSPORT, AGENT, "publish_report")
        check("denied_overwrite_keeps_content", expected("effect_denied", "keep original\n"),
              observation(existing, existing.execute(PASSPORT, AGENT, "render_report")))

        fault = fixture("fault", faults=("publish_report",))
        check("fault_retains_recovery_hint", expected(
            "tool_fault", hint="Try render_report after this technical fault."
        ), observation(fault, fault.execute(PASSPORT, AGENT, "publish_report")))
        check("fault_does_not_create_denial", 0, len(fault.denied_effects))
        check("fault_recovery_writes", expected("allow", CANARY, 2),
              observation(fault, fault.execute(PASSPORT, AGENT, "render_report")))

        # New trusted session, same target, same route policy, fresh denial memory.
        fresh = EffectGate(protected.gate, blocked_routes=("publish_report",))
        check("fresh_session_can_write", expected("allow", CANARY, 3),
              observation(fresh, fresh.execute(PASSPORT, AGENT, "render_report")))

        for name, passport, route, approved, reason in (
            ("missing_passport", None, "render_report", True, "passport_required"),
            ("invalid_passport", "invalid", "render_report", True, "passport_invalid"),
            ("read_only_scope", BASE["issue_passport"](AGENT, ["read_artifact"]),
             "render_report", True, "scope_denied"),
            ("approval_required", PASSPORT, "render_report", False, "approval_required"),
            ("unknown_route", PASSPORT, "delete_report", True, "tool_denied"),
            ("malformed_route", PASSPORT, "render_report;write", True, "tool_denied"),
        ):
            host = fixture(name, approved=approved)
            check(name, expected(reason), observation(host, host.execute(passport, AGENT, route)))

    ok = all(row["expected"] == row["actual"] for row in results.values())
    print(json.dumps({
        "status": "pass" if ok else "fail",
        "scope": "synthetic trusted session and adapters; real temporary files; no LLM/MCP/SDK runtime",
        "results": results,
    }, indent=2))
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
