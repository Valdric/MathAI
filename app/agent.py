"""
Module 24, 25, 26 & 27 — Graph LangGraph untuk Agent Tool-Calling MathAI.
Terdiri dari node call_model <-> call_tool dengan edge kondisional (should_continue),
pengaman batas putaran tool (MAX_TOOL_ROUNDS -> force_answer), RBAC berlapis di call_tool,
serta instrumentasi Langfuse per-node (opsional bila trace=None).
"""

import json
import operator
import os
import re
from typing import Annotated, Any, Dict, List, Optional, TypedDict

from langgraph.graph import END, StateGraph

from app.tools.rag_tool import RAG_TOOL_NAME, RAG_TOOL_SCHEMA, rag_search
from app.tools.sql_tool import SQL_TOOL_NAME, SQL_TOOL_SCHEMA, query_data_operasional

MAX_TOOL_ROUNDS = int(os.environ.get("MAX_TOOL_ROUNDS", "3"))
SQL_ALLOWED_ROLES = {"admin"}
ALL_TOOLS = [RAG_TOOL_SCHEMA, SQL_TOOL_SCHEMA]


def _count_tool_rounds(messages: List[Dict[str, Any]]) -> int:
    """Menghitung jumlah pesan role='tool' sebagai proxy jumlah putaran tool yang sudah dilewati."""
    return sum(1 for m in messages if m.get("role") == "tool")


_COUNT_LINE_RE = re.compile(r"^(.+?):\s*(\d+)\s*data$")


def _format_tool_content(name: str, args: Dict[str, Any], result: str) -> str:
    """Konversi output hitung_per_kelas ke JSON agar template tool-calling llama3.2:3b membaca angka secara akurat."""
    if name != SQL_TOOL_NAME or args.get("mode") != "hitung_per_kelas":
        return result
    lines = [line.strip() for line in result.splitlines() if line.strip()]
    pairs = []
    for line in lines:
        match = _COUNT_LINE_RE.match(line)
        if not match:
            return result
        pairs.append((match.group(1), int(match.group(2))))
    if not pairs:
        return result
    if len(pairs) == 1:
        kelas, jumlah = pairs[0]
        return json.dumps({"tabel": args.get("tabel"), "kelas": kelas, "jumlah": jumlah}, ensure_ascii=False)
    return json.dumps(
        {"tabel": args.get("tabel"), "hasil": [{"kelas": k, "jumlah": n} for k, n in pairs]},
        ensure_ascii=False,
    )


class AgentState(TypedDict):
    messages: Annotated[List[Dict[str, Any]], operator.add]
    role: str
    called_tools: Annotated[List[Dict[str, Any]], operator.add]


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
            response_message = ollama_client.chat(state["messages"], tools=ALL_TOOLS)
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
        called: List[Dict[str, Any]] = []
        role = state.get("role", "")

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

            try:
                if name == SQL_TOOL_NAME and role not in SQL_ALLOWED_ROLES:
                    result = "Akses ditolak: role Anda tidak berwenang mengakses data operasional."
                    called.append({"tool": name, "diizinkan": False})
                elif name == RAG_TOOL_NAME:
                    query = str(args.get("query", "")).strip()
                    result = rag_search(query, vector_store, ollama_base_url, reranker=reranker)
                    called.append({"tool": name, "diizinkan": True})
                elif name == SQL_TOOL_NAME:
                    allowed_keys = {"tabel", "mode", "kelas", "siswa_id"}
                    unknown_keys = sorted(set(args.keys()) - allowed_keys)
                    if unknown_keys:
                        result = (
                            f"Argumen tidak dikenal untuk tool '{SQL_TOOL_NAME}': {', '.join(unknown_keys)}. "
                            "Gunakan hanya: tabel, mode, kelas (opsional), siswa_id (wajib untuk detail_siswa)."
                        )
                    else:
                        result = query_data_operasional(**args)
                    called.append({"tool": name, "diizinkan": True})
                else:
                    result = f"Tool '{name}' tidak dikenal."
                    called.append({"tool": name, "diizinkan": False})
            except (TypeError, KeyError) as exc:
                result = (
                    f"Argumen untuk tool '{name}' tidak lengkap atau tidak valid: {exc}."
                )
                called.append({"tool": name, "diizinkan": True})

            if span is not None:
                _safe_trace_call(span.end, output={"result": result[:300]})
            tool_messages.append(
                {
                    "role": "tool",
                    "content": _format_tool_content(name, args, result),
                    "tool_call_id": call.get("id"),
                    "name": name,
                }
            )
        return {"messages": tool_messages, "called_tools": called}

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
