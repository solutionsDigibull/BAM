"""A reference LangGraph over Bifrost (ADR 0047, #1122): draft, then critique, one revision at most.

Scaffolding for the capability, not wired into any pipeline stage. It shows the shape a real graph
takes:

- Two nodes and one conditional edge. The loop is bounded by `max_revisions` in the state, not by
  luck, so a critic that never approves still ends the run (draft, critique, revise, critique:
  four calls at most).
- Nodes take a `BaseChatModel`; production passes a `BifrostChatModel`, tests pass a fake. Nothing
  in here names a provider.
- It is async because it runs inside a Temporal activity. LangGraph never runs in workflow code,
  which must stay deterministic (ADR 0047, decision 5).
"""

from typing import TypedDict, cast

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

DRAFT_SYSTEM = (
    "Write a short answer to the task. If you are given feedback, revise your last draft."
)
CRITIQUE_SYSTEM = (
    "Review the draft against the task. Reply 'OK' alone if it is good enough; otherwise reply "
    "'REVISE:' followed by what to fix."
)


class DraftState(TypedDict):
    task: str
    draft: str
    critique: str
    revisions: int  # how many times the critique sent the draft back


def _approved(critique: str) -> bool:
    return critique.strip().upper().startswith("OK")


def build_draft_critique_graph(
    model: BaseChatModel, *, max_revisions: int = 1
) -> CompiledStateGraph[DraftState, None, DraftState, DraftState]:
    """Compile the graph. `max_revisions` is the most times a critique may send the draft back."""

    async def draft(state: DraftState) -> dict[str, object]:
        feedback = state["critique"]
        prompt = (
            state["task"]
            if not feedback
            else (f"{state['task']}\n\nYour last draft:\n{state['draft']}\n\nFeedback:\n{feedback}")
        )
        reply = await model.ainvoke([SystemMessage(DRAFT_SYSTEM), HumanMessage(prompt)])
        return {"draft": str(reply.text), "revisions": state["revisions"] + (1 if feedback else 0)}

    async def critique(state: DraftState) -> dict[str, object]:
        reply = await model.ainvoke(
            [
                SystemMessage(CRITIQUE_SYSTEM),
                HumanMessage(f"Task:\n{state['task']}\n\nDraft:\n{state['draft']}"),
            ]
        )
        return {"critique": str(reply.text)}

    def after_critique(state: DraftState) -> str:
        if _approved(state["critique"]) or state["revisions"] >= max_revisions:
            return END
        return "draft"

    graph = StateGraph(DraftState)
    graph.add_node("draft", draft)
    graph.add_node("critique", critique)
    graph.add_edge(START, "draft")
    graph.add_edge("draft", "critique")
    graph.add_conditional_edges("critique", after_critique)
    return graph.compile()


async def run_draft_critique(
    task: str, *, model: BaseChatModel, max_revisions: int = 1
) -> DraftState:
    """Run the graph. In production `model` is `BifrostChatModel("sbam-...", settings=settings)`."""
    graph = build_draft_critique_graph(model, max_revisions=max_revisions)
    result = await graph.ainvoke({"task": task, "draft": "", "critique": "", "revisions": 0})
    return cast(DraftState, result)
