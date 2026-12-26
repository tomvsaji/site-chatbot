"""Shared answers for one loaded public site index."""

import math
import re
import time
from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
from threading import Lock


GENERATED_LIMIT = 256
GENERATED_TTL_SECONDS = 3600
VISITOR_CONTEXT = re.compile(
    r"\b(?:my|our|mine|ours|we|us|i am|i have|i['’]m|i['’]ve)\b"
    r"|[\w.+-]+@[\w.-]+\.[a-z]{2,}|https?://|\x60|[\r\n]",
    re.IGNORECASE,
)


FAQ = [
    {'questions': {'what does tom write about', 'what do you write about'},
     'answer': 'Tom writes about reliable SQL agents, the explorer pattern for text-to-SQL, coding models such as Composer 2, and personal agent systems such as Dreamer. Browse his writing for the full articles. [1]',
     'sources': [{'number': 1, 'name': 'site-writing.md', 'title': "Tom's writing", 'url': 'https://tomvsaji.com/writing'}]},
    {'questions': {'what does tom specialize in', 'what do you specialize in', 'what is your expertise'},
     'answer': 'Tom is a Senior AI Engineer focused on Azure AI, agentic systems, and enterprise LLM platforms. He designs and builds production AI systems using Azure OpenAI, retrieval-augmented generation, and multi-agent orchestration. [1]',
     'sources': [{'number': 1, 'name': 'tom-facts.md', 'title': 'About Tom', 'url': 'https://tomvsaji.com/about'}]},
    {'questions': {'how can i contact tom', 'how can i contact you', 'how do i contact tom'},
     'answer': 'You can email Tom at tomvellavoor@gmail.com or find his public profiles on GitHub (github.com/tomvsaji) and LinkedIn (linkedin.com/in/tom-v-saji). [1]',
     'sources': [{'number': 1, 'name': 'tom-facts.md', 'title': 'Contact Tom', 'url': 'https://tomvsaji.com/about'}]},
    {'questions': {'what are tom\'s side projects', 'what side projects has tom built', 'what are your side projects'},
     'answer': 'Tom lists two side projects: AI Agent Builder Platform, with a visual agent builder and self-hostable RAG runtime; and LangChain RAG Agent, with persistent chat memory, a vector database, and a REST API. [1]',
     'sources': [{'number': 1, 'name': 'tom-facts.md', 'title': 'Side projects', 'url': 'https://tomvsaji.com/'}]},
]


def normalize_question(question):
    return ' '.join(question.casefold().split()).rstrip('?.!')


def can_cache_generated(question):
    return not VISITOR_CONTEXT.search(question)


def unit_vector(vector):
    norm = math.sqrt(sum(float(value) ** 2 for value in vector))
    if not math.isfinite(norm) or norm == 0:
        raise ValueError('Invalid FAQ embedding')
    return tuple(float(value) / norm for value in vector)


class AnswerCache:
    def __init__(self, embed, entries=FAQ):
        self.embed = embed
        self.entries = entries
        self.vectors = None
        self.lock = Lock()
        self.generated = OrderedDict()
        self.generated_lock = Lock()

    def lookup_generated(self, question):
        key = sha256(question.encode()).digest()
        with self.generated_lock:
            entry = self.generated.pop(key, None)
            if entry is None or entry[0] <= time.monotonic():
                return None
            self.generated[key] = entry
            return deepcopy(entry[1])

    def remember_generated(self, question, result):
        key = sha256(question.encode()).digest()
        reply = {'answer': result['answer'], 'sources': deepcopy(result['sources'])}
        with self.generated_lock:
            self.generated[key] = (time.monotonic() + GENERATED_TTL_SECONDS, reply)
            self.generated.move_to_end(key)
            if len(self.generated) > GENERATED_LIMIT:
                self.generated.popitem(last=False)

    def lookup(self, question):
        normalized = normalize_question(question)
        for entry in self.entries:
            if normalized in entry['questions']:
                return entry

        # Keep compound questions, qualifications and instructions on the agent path.
        if (not can_cache_generated(question) or len(question) > 120 or len(normalized.split()) > 14
                or re.search(r'[?.!;:\n]', question.strip().rstrip('?'))
                or re.search(r"\b(?:not|never|except|without|and|or|but|only|since|before|after|instead)\b|n['’]t", normalized)):
            return None

        with self.lock:
            if self.vectors is None:
                self.vectors = tuple(
                    tuple(unit_vector(next(self.embed(alias))) for alias in sorted(entry['questions']))
                    for entry in self.entries
                )
        query = unit_vector(next(self.embed(normalized)))
        scores = [max(sum(a * b for a, b in zip(query, vector, strict=True)) for vector in aliases)
                  for aliases in self.vectors]
        best, second = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)[:2]
        if scores[best] >= 0.90 and scores[best] - scores[second] >= 0.08:
            return self.entries[best]
        return None
