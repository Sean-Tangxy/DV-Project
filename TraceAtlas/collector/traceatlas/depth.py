"""Versioned rules for opt-in, project-specific runtime checks."""
RULE_VERSION = "project-checks/2"


def classify(evidence):
    """Only completed checks from the project adapter can establish depth."""
    verified = [e for e in evidence if e["payload"].get("verified") is True]
    kinds = {e["payload"].get("kind") for e in verified}
    if "mock_call_check" in kinds and ("traceatlas_ui_check" in kinds or "sqlite_engine_check" in kinds):
        level, reason = "unknown", "multiple checked boundaries; split checks into separately scoped executions"
    elif "traceatlas_ui_check" in kinds:
        level, reason = "D4", "TraceAtlas UI reference: actual browser input changed the project and visible result"
    elif "sqlite_engine_check" in kinds:
        level, reason = "D3", "SQLite reference: identified native SQLite and verified an SQL write/read round trip"
    elif "mock_call_check" in kinds:
        level, reason = "D2", "project adapter observed a called mock and verified its arguments"
    elif "pure_value_check" in kinds:
        level, reason = "D1", "reference adapter verified local value for its bounded pure function"
    else:
        level, reason = "unknown", "no supported project adapter established the checked path"
    return {"depth": level, "reason": reason, "rule_version": RULE_VERSION,
            "evidence_ids": [e["event_id"] for e in verified], "scope": "project-adapter checks"}


def reclassify(events):
    """Recompute from recorded checks even if an old classification already exists."""
    by_execution = {}
    for e in events:
        eid = e.get("execution_id")
        if eid and e["event_type"] == "execution.started":
            by_execution.setdefault(eid, [])
        if eid and e["event_type"] == "environment.observed":
            by_execution.setdefault(eid, []).append(e)
    return {eid: classify(checks) for eid, checks in by_execution.items()}


if __name__ == "__main__":
    import argparse
    import json
    from .store import Store

    parser = argparse.ArgumentParser(description="Recompute project depth from durable raw events.")
    parser.add_argument("--project", required=True)
    parser.add_argument("--state", required=True)
    parser.add_argument("--run")
    options = parser.parse_args()
    events = Store(options.project, options.state).events(**({"run_id": options.run} if options.run else {}))
    print(json.dumps(reclassify(events), ensure_ascii=False, indent=2))
