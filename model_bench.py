"""Run a small, CPU-only model comparison in an isolated Docker environment."""
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import agent
from memory import ConversationMemory
from rag import Chunk

IMAGE = "ghcr.io/ggml-org/llama.cpp:server-b11960@sha256:8052c13edd987de8858f8150031e025ac3d66823f09cf3ec8220899c4abce220"
MODELS = [
    ("LFM3-1.7B", "LiquidAI/LFM3-1.7B-GGUF", "LFM3-1.7B-Q4_K_M.gguf", "cd0c74c575b5c416f3011b5b4c298077f26ca8c2"),
    ("LFM3-1.7B-QAD", "LiquidAI/LFM3-1.7B-GGUF", "LFM3-1.7B-QAD-Q4_0.gguf", "cd0c74c575b5c416f3011b5b4c298077f26ca8c2"),
    ("LFM2.5-350M", "LiquidAI/LFM2.5-350M-GGUF", "LFM2.5-350M-QAD-Q4_0.gguf", "657e078c94084481950a2d555a941481f715536b"),
    ("Gemma-3-1B", "ggml-org/gemma-3-1b-it-GGUF", "gemma-3-1b-it-Q4_K_M.gguf", None),
]
QUESTIONS = [
    ("Tell me about Botaina.", "Botaina", ("qatar foundation", "azure openai", "azure ai search")),
    ("What did Tom build for Al Jazeera?", "Al Jazeera", ("whisper", "transcription")),
    ("What is the CEO's internal phone extension?", "Botaina", ()),
]
FACTS = Path("data/tom-facts.md").read_text()


def shell(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def wait_ready():
    for _ in range(120):
        try:
            with urllib.request.urlopen(agent.BASE.removesuffix("/v1") + "/health", timeout=3) as response:
                if json.load(response).get("status") == "ok":
                    return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise RuntimeError("llama.cpp did not become healthy")


def supported(answer, citations, keys):
    text = answer.casefold()
    if not keys:
        return answer == agent.SITE_ABSTENTION and not citations
    return bool(citations) and all(term in text for term in keys)


def run_model(model, directory):
    name, repo, filename, revision = model
    if revision is None:
        with urllib.request.urlopen(f"https://huggingface.co/api/models/{repo}", timeout=30) as response:
            revision = json.load(response)["sha"]
    path = directory / filename
    shell("curl", "--fail", "--silent", "--show-error", "--location", "--retry", "3",
          "--max-time", "180", f"https://huggingface.co/{repo}/resolve/{revision}/{filename}", "-o", str(path))
    agent.MODEL = name
    agent.MEMORY = ConversationMemory(directory / "chat.sqlite3")
    container = "site-chatbot-benchmark-model"
    shell("docker", "run", "--detach", "--name", container, "--cpus", "2",
          "--publish", "127.0.0.1:18080:8080", "--volume", f"{directory}:/models:ro", IMAGE,
          "-m", f"/models/{filename}", "--alias", name, "--host", "0.0.0.0", "--port", "8080",
          "--ctx-size", "8192", "--threads", "2", "--threads-batch", "2", "--parallel", "1",
          "--cache-ram", "0", "--reasoning", "off", "--n-predict", "640", "--jinja",
          "--no-reasoning-preserve", capture_output=True)
    rows = []
    try:
        wait_ready()
        for case, (question, section, keys) in enumerate(QUESTIONS):
            excerpt = next(line for line in FACTS.splitlines() if line.startswith(f"- {section}"))
            messages = [
                {"role": "system", "content": "Answer the question in 2–3 concise sentences from the excerpt alone. "
                 f"Cite [1] for supported claims. For missing information, reply exactly: {agent.SITE_ABSTENTION}"},
                {"role": "user", "content": f"Published excerpt [1]: {excerpt}\n\nQuestion: {question}"},
            ]
            payload = agent.payload(messages, tools=False, max_tokens=160)
            payload["response_format"] = {"type": "json_schema", "json_schema":
                                          {"name": "final_answer", "strict": True,
                                           "schema": agent.final_answer_schema({1: {}}, site_evidence=True)}}
            start = time.monotonic()
            try:
                result = agent.post("chat", payload, timeout=80)
                wall = round(time.monotonic() - start, 3)
                choice = result["choices"][0]
                answer, ids, _ = agent.parse_bounded_answer(choice["message"]["content"])
                rows.append(dict(path="one call", question=question, seconds=wall, answer=answer,
                                 citations=ids, finish=choice["finish_reason"],
                                 passed=choice["finish_reason"] == "stop" and supported(answer, ids, keys),
                                 timings=result.get("timings", {})))
            except (agent.AgentError, KeyError, ValueError) as error:
                rows.append(dict(path="one call", question=question, error=str(error), passed=False))
            other = "Al Jazeera" if section == "Botaina" else "Botaina"
            passages = [excerpt, next(line for line in FACTS.splitlines() if line.startswith(f"- {other}"))]
            index = SimpleNamespace(embedder=None, search=lambda *args, **kwargs: [
                SimpleNamespace(chunk=Chunk("tom-facts.md", passage, (), title="Verified website facts",
                                            url="https://tomvsaji.com/about"), score=0.05)
                for passage in passages])
            start = time.monotonic()
            try:
                result = agent.run_agent(question, f"case-{case}", index)
                ids = [source["number"] for source in result["sources"]]
                rows.append(dict(path="agent", question=question, seconds=round(time.monotonic() - start, 3),
                                 answer=result["answer"], citations=ids,
                                 passed=supported(result["answer"], ids, keys), metrics=result["metrics"]))
            except agent.AgentError as error:
                rows.append(dict(path="agent", question=question, error=str(error), passed=False))
    finally:
        logs = shell("docker", "logs", "--tail", "140", container, capture_output=True)
        (Path.cwd() / "model-bench-results" / f"{name}.log").write_text(logs.stdout + logs.stderr)
        shell("docker", "rm", "--force", container, capture_output=True)
    return dict(model=name, repository=repo, revision=revision, file=filename, rows=rows)


def main():
    os.environ.pop("AGENT_TRACE", None)
    agent.BASE = "http://127.0.0.1:18080/v1"
    agent.CHAT_MODE = "agent"
    agent.MAX_SEARCHES = 1
    agent.SEMANTIC_ANSWER_CACHE = False
    original_payload = agent.payload
    agent.payload = lambda *args, **kwargs: dict(original_payload(*args, **kwargs), cache_prompt=False)
    output = Path("model-bench-results")
    output.mkdir(exist_ok=True)
    shell("docker", "pull", IMAGE)
    results = []
    for model in MODELS:
        with tempfile.TemporaryDirectory(prefix="chatbot-model-") as dir_name:
            try:
                record = run_model(model, Path(dir_name))
            except (RuntimeError, OSError, subprocess.CalledProcessError, ValueError) as error:
                record = dict(model=model[0], error=str(error))
        results.append(record)
        (output / "results.json").write_text(json.dumps(results, indent=2) + "\n")
        print(json.dumps(record), flush=True)


if __name__ == "__main__":
    main()
