"""
Module 22 — LLM-as-Judge Lokal (Faithfulness & Relevance skala 1-5) via Ollama
MathAI (Asisten AI Matematika SMA Kelas 10–12)
"""

import re
from typing import Any, Dict

from app.ollama_client import OllamaClient

JUDGE_SYSTEM_PROMPT = """Kamu adalah evaluator jawaban AI. Kamu akan diberikan KONTEKS,
PERTANYAAN, dan JAWABAN. Tugasmu menilai dua hal dengan skor 1-5:
1. FAITHFULNESS: apakah JAWABAN didukung penuh oleh KONTEKS (bukan mengarang)?
   1 = mengarang total, 5 = seluruh klaim didukung konteks.
2. RELEVANCE: apakah JAWABAN benar-benar menjawab PERTANYAAN?
   1 = tidak nyambung, 5 = menjawab tepat sasaran.
Jawab HANYA dalam format persis:
FAITHFULNESS: <angka>
RELEVANCE: <angka>
Jangan tambahkan penjelasan lain."""


def judge_answer(judge_client: OllamaClient, context: str, question: str, answer: str) -> Dict[str, Any]:
    """
    Menilai faithfulness dan relevance jawaban (skala 1-5) secara offline lewat OllamaClient.
    Bila output gagal diparse, di luar skala 1-5, atau berisi pesan fallback saat Ollama offline,
    skor dikembalikan sebagai None — caller sebaiknya memeriksa field `raw` untuk diagnosis.
    """
    prompt = f"KONTEKS:\n{context}\n\nPERTANYAAN:\n{question}\n\nJAWABAN:\n{answer}"
    raw = judge_client.generate(system_prompt=JUDGE_SYSTEM_PROMPT, user_message=prompt)

    # Guard [1-5](?!\d) menjaga agar output 3B di luar skala (mis. 0, 6, 10) dianggap gagal parse (None)
    faithfulness = re.search(r"FAITHFULNESS:\s*([1-5])(?!\d)", raw, re.IGNORECASE)
    relevance = re.search(r"RELEVANCE:\s*([1-5])(?!\d)", raw, re.IGNORECASE)
    return {
        "faithfulness": int(faithfulness.group(1)) if faithfulness else None,
        "relevance": int(relevance.group(1)) if relevance else None,
        "raw": raw,
    }
