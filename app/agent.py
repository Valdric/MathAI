"""
Module 24, 25 & 26 — Graph LangGraph untuk Agent Tool-Calling MathAI.
Terdiri dari node call_model <-> call_tool dengan edge kondisional (should_continue),
pengaman batas putaran tool (MAX_TOOL_ROUNDS -> force_answer), serta instrumentasi
Langfuse per-node (opsional bila trace=None).
"""

import json
import operator
import os
from typing import Annotated, Any, Dict, List, Optional, TypedDict

from langgraph.graph import END, StateGraph

from app.tools.rag_tool import RAG_TOOL_NAME, RAG_TOOL_SCHEMA, rag_search
from app.tools.sql_tool import SQL_TOOL_NAME, SQL_TOOL_SCHEMA, query_data_operasional

MAX_TOOL_ROUNDS = int(os.environ.get("MAX_TOOL_ROUNDS", "3"))


def _count_tool_rounds(messages: List[Dict[str, Any]]) -> int:
    """Menghitung jumlah pesan role='tool' sebagai proxy jumlah putaran tool yang sudah dilewati."""
    return sum(1 for m in messages if m.get("role") == "tool")


class AgentState(TypedDict):
    messages: Annotated[List[Dict[str, Any]], operator.add]


def _safe_trace_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception:
        return None


def build_agent(
    ollama_client: Any,
    vector_store: Any,
    ollama_base_url: str,
    reranker: Optional[Any] = None,
    trace: Optional[Any] = None,
    model_name: str = "llama3.2:3b",
):
    """Membangun dan mengompilasi StateGraph LangGraph (call_model <-> call_tool) untuk satu request."""
    tools_schema = [RAG_TOOL_SCHEMA, SQL_TOOL_SCHEMA]

    def call_model(state: AgentState) -> Dict[str, Any]:
        generation = (
            _safe_trace_call(
                trace.generation,
                name="agent_call_model",
                model=model_name,
                input=state["messages"],
            )
            if trace
            else None
        )

        try:
            response_message = ollama_client.chat(state["messages"], tools=tools_schema)
        except Exception as exc:
            if generation is not None:
                _safe_trace_call(generation.end, level="ERROR", status_message=str(exc))
            raise

        if generation is not None:
            _safe_trace_call(generation.end, output=response_message)
        return {"messages": [response_message]}

    def call_tool(state: AgentState) -> Dict[str, Any]:
        last_message = state["messages"][-1]
        tool_messages: List[Dict[str, Any]] = []
        for call in last_message.get("tool_calls", []):
            func = call.get("function") or {}
            name = func.get("name", "")
            raw_args = func.get("arguments")
            if isinstance(raw_args, str):
                try:
                    parsed = json.loads(raw_args)
                    args = parsed if isinstance(parsed, dict) else {}
                except (ValueError, TypeError):
                    args = {}
            elif isinstance(raw_args, dict):
                args = raw_args
            else:
                args = {}

            span = (
                _safe_trace_call(trace.span, name=f"agent_tool:{name}", input=args)
                if trace
                else None
            )

            if name == RAG_TOOL_NAME:
                try:
                    query = str(args.get("query", "")).strip()
                    result = rag_search(query, vector_store, ollama_base_url, reranker=reranker)
                except TypeError as exc:
                    result = f"Argumen untuk tool '{RAG_TOOL_NAME}' tidak lengkap atau tidak valid: {exc}"
            elif name == SQL_TOOL_NAME:
                try:
                    allowed_keys = {"tabel", "mode", "kelas", "siswa_id"}
                    unknown_keys = sorted(set(args.keys()) - allowed_keys)
                    if unknown_keys:
                        result = (
                            f"Argumen tidak dikenal untuk tool '{SQL_TOOL_NAME}': {', '.join(unknown_keys)}. "
                            "Gunakan hanya: tabel, mode, kelas (opsional), siswa_id (wajib untuk detail_siswa)."
                        )
                    else:
                        result = query_data_operasional(**args)
                except TypeError as exc:
                    result = (
                        f"Argumen untuk tool '{SQL_TOOL_NAME}' tidak lengkap atau tidak valid: {exc}. "
                        "Wajib menyertakan 'tabel' dan 'mode'."
                    )
            else:
                result = f"Tool '{name}' tidak dikenal."

            if span is not None:
                _safe_trace_call(span.end, output={"result": result[:300]})
            tool_messages.append({"role": "tool", "content": result})
        return {"messages": tool_messages}

    def force_answer(state: AgentState) -> Dict[str, Any]:
        generation = (
            _safe_trace_call(
                trace.generation,
                name="agent_force_answer",
                model=model_name,
                input=state["messages"],
            )
            if trace
            else None
        )

        try:
            response_message = ollama_client.chat(state["messages"])  # tanpa parameter tools
        except Exception as exc:
            if generation is not None:
                _safe_trace_call(generation.end, level="ERROR", status_message=str(exc))
            raise

        if generation is not None:
            _safe_trace_call(generation.end, output=response_message)
        return {"messages": [response_message]}

    def should_continue(state: AgentState) -> str:
        last_message = state["messages"][-1]
        if last_message.get("tool_calls"):
            if _count_tool_rounds(state["messages"]) >= MAX_TOOL_ROUNDS:
                return "force_answer"
            return "call_tool"
        return END

    graph = StateGraph(AgentState)
    graph.add_node("call_model", call_model)
    graph.add_node("call_tool", call_tool)
    graph.add_node("force_answer", force_answer)
    graph.set_entry_point("call_model")
    graph.add_conditional_edges(
        "call_model",
        should_continue,
        {"call_tool": "call_tool", "force_answer": "force_answer", END: END},
    )
    graph.add_edge("call_tool", "call_model")
    graph.add_edge("force_answer", END)

    return graph.compile()
