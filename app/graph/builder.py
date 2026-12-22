from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from app.graph.state import VeriDeskState
from app.graph.nodes.pipeline import (
    assembler_node,
    deconstructor_node,
    ingest_node,
    process_question_node,
)


def fan_out_questions(state: VeriDeskState):
    return [
        Send("process_question", {"job_id": state["job_id"], "customer_id": state["customer_id"], "question": q})
        for q in state["questions"]
    ]


def build_graph():
    builder = StateGraph(VeriDeskState)
    builder.add_node("ingest", ingest_node)
    builder.add_node("deconstructor", deconstructor_node)
    builder.add_node("process_question", process_question_node)
    builder.add_node("assembler", assembler_node)

    builder.add_edge(START, "ingest")
    builder.add_edge("ingest", "deconstructor")
    builder.add_conditional_edges("deconstructor", fan_out_questions, ["process_question"])
    builder.add_edge("process_question", "assembler")
    builder.add_edge("assembler", END)
    return builder.compile()