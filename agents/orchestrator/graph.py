"""One checkpointed LangGraph thread per company, application, case and revision."""
import sqlite3
from contextlib import closing
from typing import TypedDict
from uuid import NAMESPACE_URL, uuid5

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from investigation import propose
from reviewer import review
from storage import encode

MAX_CORRECTIONS = 2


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


def workflow(store, investigator, reviewer, saver):
    def investigate_case(state):
        proposal = propose(store, state["scope"], state["incident_id"], state["revision"],
                           investigator, state.get("feedback"))
        return {"proposal": proposal}

    def review_case(state):
        verdict = review(store, state["scope"], state["incident_id"], state["revision"],
                         state["proposal"], reviewer)
        attempt = {"attempt": state["corrections"] + 1, "proposal": state["proposal"],
                   "review": verdict}
        return {"verdict": verdict, "history": [*state["history"], attempt]}

    def route(state):
        if state["verdict"]["decision"] == "needs_revision" and state["corrections"] < MAX_CORRECTIONS:
            return "correct"
        return "finalize"

    def correct(state):
        return {"corrections": state["corrections"] + 1,
                "feedback": {"previous_proposal": state["proposal"], "review": state["verdict"]}}

    def finalize(state):
        decision = state["verdict"]["decision"]
        status = {"approved": "awaiting_admin_approval", "needs_revision": "corrections_exhausted",
                  "needs_evidence": "needs_evidence", "rejected": "rejected"}[decision]
        result = {**state["proposal"], "investigation_id": state["investigation_id"],
                  "corrections": state["corrections"], "history": state["history"],
                  "review": state["verdict"], "status": status, "requires_admin": True}
        # Keep raw model wording inside the history, outside the final finding.
        result.pop("model_finding", None)
        # An unapproved draft is available only in the audit history.
        if decision != "approved":
            result.update(rule_draft=None, outcome="needs_evidence" if decision == "needs_evidence"
                          else "manual_review", recommendation=state["verdict"]["reason"])
        return {"final": result}

    graph = StateGraph(State)
    for node, run in (("investigate", investigate_case), ("review", review_case),
                      ("correct", correct), ("finalize", finalize)):
        graph.add_node(node, run)
    graph.add_edge(START, "investigate")
    graph.add_edge("investigate", "review")
    graph.add_conditional_edges("review", route, ["correct", "finalize"])
    graph.add_edge("correct", "investigate")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=saver)


def run_case(store, scope, incident_id, revision, investigator, reviewer):
    existing = store.reviewed(scope, incident_id, revision)
    if existing:
        return existing
    # Serialize graph writers for this local DB, including across CLI processes.
    # The sidecar transaction releases on process death without blocking case input.
    with closing(sqlite3.connect(str(store.path) + ".workflow-lock", timeout=10)) as lock, lock:
        lock.execute("BEGIN IMMEDIATE")
        existing = store.reviewed(scope, incident_id, revision)
        if existing:
            return existing
        return _resume(store, scope, incident_id, revision, investigator, reviewer)


def _resume(store, scope, incident_id, revision, investigator, reviewer):
    thread = str(uuid5(NAMESPACE_URL, encode(["shield-review-v1", scope, incident_id, revision])))
    config = {"configurable": {"thread_id": thread}}
    initial = {"scope": scope, "incident_id": incident_id, "revision": revision,
               "investigation_id": thread, "history": [], "corrections": 0}
    with SqliteSaver.from_conn_string(str(store.path)) as saver:
        graph = workflow(store, investigator, reviewer, saver)
        snapshot = graph.get_state(config)
        if snapshot.values.get("final"):
            result = snapshot.values["final"]
        else:
            # Resume the failed node, never spend a correction on transport failures.
            result = graph.invoke(None if snapshot.next else initial, config,
                                  durability="sync")["final"]
    return store.finish_review(result)
