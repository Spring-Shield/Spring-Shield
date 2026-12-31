"""One checkpointed LangGraph thread per company, application, case and revision."""
from contextlib import closing
import sqlite3
import time
from typing import TypedDict
from uuid import NAMESPACE_URL, uuid5
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from contract import ContractError, identifier, revision as valid_revision, validate_scope
from investigation import ModelError, propose
from reviewer import problem, review
from storage import encode
from .logging_utils import log_event, new_correlation_id
MAX_CORRECTIONS = 2
_STATUS_BY_DECISION = {
    "approved": "awaiting_admin_approval",
    "needs_revision": "corrections_exhausted",
    "needs_evidence": "needs_evidence",
    "rejected": "rejected",
}
class CaseTimeoutError(ModelError):
    def __init__(self, message="Case investigation exceeded timeout."):
        super().__init__(message, retryable=False)
class State(TypedDict, total=False):
    scope: dict
    incident_id: str
    revision: int
    investigation_id: str
    corrections: int
    proposal: dict
    verdict: dict
    history: list[dict]
    feedback: dict
    final: dict
def validate_case_request(scope, incident_id, case_revision):
    validate_scope(scope)
    if not identifier(incident_id):
        raise ContractError("incident_id must be a valid identifier.")
    if not valid_revision(case_revision):
        raise ContractError("revision must be a positive integer.")
def _check_deadline(deadline, correlation_id, stage):
    if deadline is not None and time.monotonic() >= deadline:
        log_event("case_timeout", correlation_id=correlation_id, level="ERROR", stage=stage)
        raise CaseTimeoutError(f"Case exceeded timeout during {stage}.")
def workflow(store, investigator, reviewer, saver, *, correlation_id=None, deadline=None):
    cid = correlation_id or new_correlation_id()
    def investigate_case(state):
        _check_deadline(deadline, cid, "investigate")
        log_event("node_started", correlation_id=cid, node="investigate",
                  incident_id=state["incident_id"], revision=state["revision"],
                  attempt=state["corrections"] + 1)
        proposal = propose(store, state["scope"], state["incident_id"], state["revision"],
                           investigator, state.get("feedback"))
        log_event("node_completed", correlation_id=cid, node="investigate",
                  outcome=proposal.get("outcome"),
                  validation_error=bool(proposal.get("validation_error")))
        return {"proposal": proposal}
    def route_after_investigate(state):
        if state["proposal"].get("validation_error"):
            return "validation_failed"
        return "review"
    def record_validation_failure(state):
        verdict = problem(state["proposal"]["finding"], "needs_revision")
        attempt = {"attempt": state["corrections"] + 1, "proposal": state["proposal"],
                   "review": verdict}
        log_event("node_completed", correlation_id=cid, node="validation_failed",
                  decision=verdict["decision"], source=verdict.get("source"))
        return {"verdict": verdict, "history": [*state["history"], attempt]}
    def review_case(state):
        _check_deadline(deadline, cid, "review")
        log_event("node_started", correlation_id=cid, node="review",
                  incident_id=state["incident_id"], revision=state["revision"],
                  attempt=state["corrections"] + 1)
        verdict = review(store, state["scope"], state["incident_id"], state["revision"],
                         state["proposal"], reviewer)
        attempt = {"attempt": state["corrections"] + 1, "proposal": state["proposal"],
                   "review": verdict}
        log_event("node_completed", correlation_id=cid, node="review",
                  decision=verdict["decision"], source=verdict.get("source"))
        return {"verdict": verdict, "history": [*state["history"], attempt]}
    def route(state):
        if state["verdict"]["decision"] == "needs_revision" and state["corrections"] < MAX_CORRECTIONS:
            return "correct"
        return "finalize"
    def correct(state):
        return {"corrections": state["corrections"] + 1,
                "feedback": {"previous_proposal": state["proposal"], "review": state["verdict"]}}
    def finalize(state):
        decision = state["verdict"].get("decision")
        verdict = state["verdict"]
        if decision not in _STATUS_BY_DECISION:
            log_event("unexpected_verdict_decision", correlation_id=cid, level="ERROR",
                      decision=str(decision))
            decision = "rejected"
            verdict = problem("Unexpected reviewer decision; escalating safely.", "rejected")
        status = _STATUS_BY_DECISION[decision]
        result = {**state["proposal"], "investigation_id": state["investigation_id"],
                  "corrections": state["corrections"], "history": state["history"],
                  "review": verdict, "status": status, "requires_admin": True}
        # Keep raw model wording inside the history, outside the final finding.
        result.pop("model_finding", None)
        # An unapproved draft is available only in the audit history.
        if decision != "approved":
            result.update(rule_draft=None, outcome="needs_evidence" if decision == "needs_evidence"
                          else "manual_review", recommendation=verdict["reason"])
        log_event("case_finalized", correlation_id=cid, status=status,
                  decision=decision, corrections=state["corrections"],
                  incident_id=state["incident_id"], revision=state["revision"])
        return {"final": result}
    graph = StateGraph(State)
    for node, run in (
        ("investigate", investigate_case),
        ("validation_failed", record_validation_failure),
        ("review", review_case),
        ("correct", correct),
        ("finalize", finalize),
    ):
        graph.add_node(node, run)
    graph.add_edge(START, "investigate")
    graph.add_conditional_edges("investigate", route_after_investigate,
                                ["validation_failed", "review"])
    graph.add_conditional_edges("validation_failed", route, ["correct", "finalize"])
    graph.add_conditional_edges("review", route, ["correct", "finalize"])
    graph.add_edge("correct", "investigate")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=saver)
def run_case(store, scope, incident_id, revision, investigator, reviewer,
             *, correlation_id=None, timeout_s=None):
    validate_case_request(scope, incident_id, revision)
    cid = correlation_id or new_correlation_id()
    deadline = (time.monotonic() + timeout_s) if timeout_s is not None else None
    existing = store.reviewed(scope, incident_id, revision)
    if existing:
        log_event("case_cache_hit", correlation_id=cid, incident_id=incident_id,
                  revision=revision, status=existing.get("status"))
        return existing
    # Serialize graph writers for this local DB, including across CLI processes.
    # The sidecar transaction releases on process death without blocking case input.
    with closing(sqlite3.connect(str(store.path) + ".workflow-lock", timeout=10)) as lock, lock:
        lock.execute("BEGIN IMMEDIATE")
        existing = store.reviewed(scope, incident_id, revision)
        if existing:
            return existing
        return _resume(store, scope, incident_id, revision, investigator, reviewer,
                       correlation_id=cid, deadline=deadline)
def _resume(store, scope, incident_id, revision, investigator, reviewer,
            *, correlation_id=None, deadline=None):
    thread = str(uuid5(NAMESPACE_URL, encode(["shield-review-v1", scope, incident_id, revision])))
    config = {"configurable": {"thread_id": thread}}
    initial = {"scope": scope, "incident_id": incident_id, "revision": revision,
               "investigation_id": thread, "history": [], "corrections": 0}
    with SqliteSaver.from_conn_string(str(store.path)) as saver:
        graph = workflow(store, investigator, reviewer, saver,
                         correlation_id=correlation_id, deadline=deadline)
        snapshot = graph.get_state(config)
        if snapshot.values.get("final"):
            result = snapshot.values["final"]
        else:
            # Resume the failed node, never spend a correction on transport failures.
            result = graph.invoke(None if snapshot.next else initial, config,
                                  durability="sync")["final"]
    return store.finish_review(result)
