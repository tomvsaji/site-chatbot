"""Smoke test the real MiniLM and LFM3 routing in an isolated runner."""
import json
import os
import tempfile
import time
import urllib.request
from pathlib import Path

import agent
import vector_store
from memory import ConversationMemory
from qdrant_client import QdrantClient
from rag import load_chunks


def run():
    for _ in range(90):
        try:
            with urllib.request.urlopen(agent.BASE.removesuffix("/v1") + "/health", timeout=3):
                break
        except OSError:
            time.sleep(1)
    else:
        raise RuntimeError("llama.cpp did not start")

    vector_store.QdrantClient = lambda **kw: QdrantClient(":memory:")
    started = time.monotonic()
    index = vector_store.HybridIndex(load_chunks(Path("data")), enable_direct=True)
    print(json.dumps({"index_seconds": round(time.monotonic() - started, 2),
                      "routing_passages": len(index._direct_index[0])}), flush=True)

    cases = [
        ("Tell me about Botaina.", "a", "direct"),
        ("Tell me about Botaina.", "b", "cache"),
        ("What is Botaina?", "c", "direct"),
        ("What did Tom build for Al Jazeera?", "d", "direct"),
        ("When did Botaina launch?", "e", "agent"),
        ("Tell me about Botaina and the avatar platform.", "f", "agent"),
        ("How does it work?", "a", "agent"),
    ]
    mismatches = []
    for question, session, expected in cases:
        match = index.direct_evidence(question)
        try:
            result = agent.run_agent(question, session, index)
        except agent.AgentError as error:
            print(json.dumps({"question": question, "match": match.chunk.text if match else None,
                              "error": str(error), "expected": expected}), flush=True)
            mismatches.append(question)
            continue
        metrics = result["metrics"]
        print(json.dumps({"question": question, "expected": expected, "route": metrics["answer_route"],
                          "match": match.chunk.text if match else None, "score": match.score if match else None,
                          "model_calls": metrics["model_calls"], "elapsed_ms": metrics["elapsed_ms"],
                          "answer_cache_stored": metrics["answer_cache_stored"], "answer": result["answer"],
                          "sources": [source["url"] for source in result["sources"]]}), flush=True)
        if metrics["answer_route"] != expected:
            mismatches.append(question)
    if mismatches:
        raise RuntimeError(f"Unexpected paths: {mismatches}")


with tempfile.TemporaryDirectory() as directory:
    agent.MEMORY = ConversationMemory(Path(directory) / "memory.sqlite3")
    run()
