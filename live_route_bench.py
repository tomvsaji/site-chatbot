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

    history = [
        {"role": "user", "content": "Tell me about Botaina."},
        {"role": "assistant", "content": "Botaina is an enterprise chatbot for the Qatar Foundation. It uses Azure OpenAI and Azure AI Search to handle over 3,000 daily queries with about a 90% resolution rate. [1]"},
    ]
    cases = ["Summarize our conversation so far.", "How does it work?"]
    results = {}
    for question in cases:
        runs = []
        for enabled in (True, False):
            key = f"{question}-{enabled}"
            agent.MEMORY.append(key, history, index.embedder)
            agent.DIRECT_SITE_ANSWER = enabled
            original_direct = index.direct_evidence
            def unexpected_direct(_):
                raise AssertionError("follow-ups must bypass one-call retrieval")
            index.direct_evidence = unexpected_direct
            try:
                response = agent.run_agent(question, key, index)
                record = {"route": response["metrics"]["answer_route"], "answer": response["answer"],
                          "model_calls": response["metrics"]["model_calls"]}
                assert record["route"] == "agent"
            except agent.AgentError as error:
                record = {"error": str(error)}
            finally:
                index.direct_evidence = original_direct
            runs.append(record)
            print(json.dumps({"question": question, "direct_enabled": enabled, **record}), flush=True)
        results[question] = runs
    assert all(r["route"] == "agent" for r in results[cases[0]])
    assert ("error" in results[cases[1]][0]) == ("error" in results[cases[1]][1])


with tempfile.TemporaryDirectory() as directory:
    agent.MEMORY = ConversationMemory(Path(directory) / "memory.sqlite3")
    run()
