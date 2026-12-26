"""Measure the real embedding model's retrieval scores on public examples."""
import json
import re
from pathlib import Path

import numpy as np
from fastembed import TextEmbedding

from rag import load_chunks

questions = [
    "Tell me about Botaina.", "What is Botaina?", "What does the Qatar Foundation chatbot do?",
    "When did Botaina launch?", "Can Botaina handle Arabic?", "Tell me about Botaina and the avatar platform.",
    "What did Tom build for Al Jazeera?", "Tell me about Al Jazeera's multilingual video platform.",
    "Explain the SQL explorer pattern.", "What does Tom specialize in?", "Which clients has Tom served?",
    "How can I contact Tom?", "What projects does Tom have?", "How does it work?", "Summarize what we discussed.",
    "Can my hospital use it?", "What is the weather tomorrow?", "What is the CEO's internal phone extension?",
]
embedder = TextEmbedding(model_name="sentence-transformers/all-MiniLM-L6-v2", threads=1)
chunks = load_chunks(Path("data"))
segments = [
    (chunk, passage.strip())
    for chunk in chunks
    for passage in re.split(r"(?<=[.!?])\s+|\n+(?=[-#*])", next(
        (part for part in reversed(chunk.text.split("\n\n")) if part), ""))
    if len(passage.split()) >= 6
]
passages = [text for _, text in segments]
short = [re.split(r"\s+[—–]\s+|:\s", text.lstrip("- "), maxsplit=1)[0] for text in passages]
queries = np.stack(list(embedder.query_embed(questions)))
queries /= np.linalg.norm(queries, axis=1)[:, None]
for label, texts in [("passages", passages), ("lead", short)]:
    vectors = np.stack(list(embedder.embed(texts, batch_size=16)))
    vectors /= np.linalg.norm(vectors, axis=1)[:, None]
    for question, row in zip(questions, queries @ vectors.T, strict=True):
        top = np.argsort(row)[-6:][::-1]
        print(json.dumps({"view":label,"question": question, "hits": [
            [round(float(row[i]), 3), segments[i][0].source, segments[i][0].heading, texts[i][:125]]
            for i in top]}), flush=True)
