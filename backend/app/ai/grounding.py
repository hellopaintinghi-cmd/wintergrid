"""Checks a model's text against the tool results of the same answer.

It proves that every number and id was returned by a tool. It cannot prove that a correct number is attached to the
right noun, which is why the cards with the original values are always shown next to the text.
"""
from __future__ import annotations

import json
import re

NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
IDS = re.compile(r"\b(?:Z\d{2}|DC\d{2}|SH\d{2}|CDP-Z\d{2}|V\d{3}|S\d{4}|R\d+-\d{4}|(?:PLN|JOB|ACT|RSV)-[A-Za-z0-9]+)\b")
DONE = re.compile(r"\b(?:I|we)(?:'ve| have|'m| am| will|'ll)?(?: now| just| already)? (?:approv|reserv|cancel|claim|redirect|dispatch|start|launch|order|updat)(?:ed|ing|e|ched|el|elled|eled)?\b", re.I)
BEST = re.compile(r"\b(?:globally|provably|mathematically|proven) (?:optimal|best)\b|\boptimal (?:plan|solution|allocation)\b", re.I)
IMPACT = re.compile(r"\b(?:sav(?:ed|es|ing)|rescu(?:ed|es|ing)) (?:\w+ ){0,3}(?:lives|people|families)\b", re.I)


def _values(text: str) -> list[float]:
    return [float(m.replace(",", "")) for m in NUMBER.findall(text)]


def problems(text: str, results: list[dict]) -> list[str]:
    """Empty list = the text may be shown."""
    pool = json.dumps(results, ensure_ascii=False)
    known, ids = _values(IDS.sub(" ", pool)), set(IDS.findall(pool))
    out = [f"{i} is not in the tool results" for i in sorted(set(IDS.findall(text)) - ids)]
    body = re.sub(r"(?m)^\s*\d+[.)]\s", " ", IDS.sub(" ", text))
    for m in NUMBER.findall(body):
        m = m.rstrip(",")
        tol = 0.5 * 10 ** -len(m.partition(".")[2]) + 1e-9
        if not any(abs(float(m.replace(",", "")) - k) <= tol for k in known):
            out.append(f"{m} is not in the tool results")
    if DONE.search(text):
        out.append("it claims an action that the copilot cannot do")
    if BEST.search(text) and "proved the allocation stage optimal" not in pool:
        out.append("it calls a plan optimal without proof from the solver")
    if IMPACT.search(text):
        out.append("it claims humanitarian impact")
    return list(dict.fromkeys(out))[:8]
