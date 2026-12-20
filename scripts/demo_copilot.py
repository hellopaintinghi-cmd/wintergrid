"""Copilot demonstration on an isolated in-memory stack: severe cold wave, shortages, plan, comparison, briefing, confirmation.

    python scripts/demo_copilot.py                    # rule-based mode, no account needed
    WINTERGRID_AI_PROVIDER=gemini GEMINI_API_KEY=... python scripts/demo_copilot.py    # real model, uses your quota

Every answer comes from the running API. The mode is printed for each one. Nothing is scripted except the questions.
"""
from __future__ import annotations

import statistics
import sys
import time

import local_stack as L
import requests

USER = "dev-coordinator-1"


def main() -> None:
    with L.Stack(None, None, None, quiet=True) as st:
        tok = requests.post(st.url + "/dev/token", json={"user": USER}, timeout=10).json()["access_token"]
        s = requests.Session()
        s.headers["Authorization"] = f"Bearer {tok}"
        cap = s.get(st.url + "/copilot/capabilities", timeout=30).json()
        print(f"Mode: {cap['mode']}" + (f", {cap['provider']} {cap['model']}" if cap["model"] else " (fixed rules, no language model)"))
        rows, history = [], []

        def stock() -> list:
            return s.get(st.url + "/overview", timeout=30).json()["centres"]

        def ask(q: str, **context) -> dict:
            r = s.post(st.url + "/copilot/chat", json={"message": q, "history": history[-8:], "context": context}, timeout=40)
            r.raise_for_status()
            d = r.json()
            rows.append(d)
            history.extend([{"role": "user", "text": q}, {"role": "assistant", "text": d["text"][:1500]}])
            print(f"\n? {q}\n{d['text']}")
            for c in d["cards"][:2]:
                b = c["source"]
                print(f"   [{c['title']}] {b['basis']}: {b['label']}, {b['reference'] or ''}")
            print(f"   mode={d['mode']} tools={[(t['name'], t['status']) for t in d['tools']]} {d['latency_ms']} ms tokens={d['usage']['input_tokens']}+{d['usage']['output_tokens']}" + (f"\n   {d['notice']}" if d["notice"] else ""))
            return d

        before = stock()
        ask("Simulate a severe cold wave")
        ask("Which resources are most urgently needed in this scenario?", page="simulator", scenario={"temperature_delta_c": -6, "duration_days": 5, "wind_delta_kmh": 8})
        a = ask("Create a plan for 72 hours with 6 degrees colder for 5 days")["actions"]
        if not a:
            sys.exit("The model drafted no plan. Ask again or use the rule-based mode.")
        print(f"\n# Coordinator confirms: {[d['value'] for d in a[0]['details']]}")
        job = s.post(f"{st.url}/copilot/actions/{a[0]['action_id']}/confirm", timeout=30).json()["items"][0]["job_id"]
        stage = None
        while (j := s.get(f"{st.url}/optimization/jobs/{job}", timeout=30).json())["status"] in ("queued", "running"):
            if j["stage"] != stage:
                stage = j["stage"]
                print(f"   {job}: {stage}")
            time.sleep(1)
        print(f"   {job}: {j['status']} in {j['seconds']} s")
        if j["status"] != "completed":
            sys.exit(str(j["error"]))
        plan = j["result"]["plan_id"]
        ask("Compare balanced and proportional allocation", page="plans", plan_id=plan)
        ask("Why does this plan leave unmet demand?", page="plans", plan_id=plan)
        ask("Generate today's relief briefing")
        print(f"\nStock unchanged by all of this: {stock() == before}")
        print(f"Answers: {len(rows)}, by a model: {sum(d['mode'] == 'ai' for d in rows)}, median {statistics.median(d['latency_ms'] for d in rows):.0f} ms, slowest {max(d['latency_ms'] for d in rows)} ms")


if __name__ == "__main__":
    main()
