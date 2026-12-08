"""Evaluation harness: triage all tickets with the live model, score against labels.

    python3 -m triage.evaluate

Writes eval/results.json (required shape plus a `details` block) and
eval/report.md (human-readable metrics + per-ticket table).
"""
from __future__ import annotations

import json
import logging
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from .config import load_settings
from .llm import OpenAICompatClient
from .pipeline import fallback_category, to_prediction, triage_ticket
from .schema import CATEGORIES, PRIORITY_RANK


def load_labels(path) -> dict[str, dict]:
    data = json.loads(path.read_text())
    rows = data["labels"] if isinstance(data, dict) else data
    return {r["id"]: r for r in rows}


def score(outcomes: list[dict], labels: dict[str, dict]) -> dict:
    scored = [o for o in outcomes if o["id"] in labels]
    n = len(scored)
    if n == 0:
        return {"category_accuracy": 0.0, "priority_agreement": 0.0, "n_labeled": 0}

    cat_ok = [o for o in scored if o["category"] == labels[o["id"]]["category"]]
    pri_ok = [o for o in scored if o["priority"] == labels[o["id"]]["priority"]]
    pri_off = [PRIORITY_RANK[o["priority"]] - PRIORITY_RANK[labels[o["id"]]["priority"]]
               for o in scored]

    confusion: dict[str, Counter] = {c: Counter() for c in CATEGORIES}
    for o in scored:
        confusion[labels[o["id"]]["category"]][o["category"]] += 1

    # Is confidence/escalation telling us anything? Compare accuracy across the split.
    def acc(rows):
        return round(sum(o["category"] == labels[o["id"]]["category"] and
                         o["priority"] == labels[o["id"]]["priority"] for o in rows)
                     / len(rows), 3) if rows else None

    esc = [o for o in scored if o["escalate"]]
    not_esc = [o for o in scored if not o["escalate"]]
    return {
        "category_accuracy": round(len(cat_ok) / n, 3),
        "priority_agreement": round(len(pri_ok) / n, 3),
        "priority_within_one": round(sum(abs(d) <= 1 for d in pri_off) / n, 3),
        "priority_over_by_count": sum(d > 0 for d in pri_off),
        "priority_under_by_count": sum(d < 0 for d in pri_off),
        "both_correct": round(sum(o in cat_ok and o in pri_ok for o in scored) / n, 3),
        "n_labeled": n,
        "exact_match_when_escalated": acc(esc),
        "exact_match_when_not_escalated": acc(not_esc),
        "category_confusion": {k: dict(v) for k, v in confusion.items() if v},
    }


def run_stats(outcomes: list[dict], llm_calls: int, wall_s: float) -> dict:
    src = Counter(o["source"] for o in outcomes)
    return {
        "tickets": len(outcomes),
        "llm_calls": llm_calls,
        "source_counts": dict(src),
        "tickets_needing_retry": sum(o["attempts"] > 1 for o in outcomes),
        "escalated": sum(o["escalate"] for o in outcomes),
        "flags": dict(Counter(f for o in outcomes for f in o["flags"])),
        "wall_seconds": round(wall_s, 1),
        "mean_latency_ms": int(sum(o["latency_ms"] for o in outcomes) / max(1, len(outcomes))),
    }


def write_report(path, metrics, stats, outcomes, labels, settings) -> None:
    lines = [
        "# Eval report", "",
        f"Model `{settings.llm_model}` at `{settings.llm_base_url}`, "
        f"{stats['tickets']} tickets, {stats['llm_calls']} model calls, "
        f"{stats['wall_seconds']}s.", "",
        "## Metrics (labeled subset, n=%d)" % metrics.get("n_labeled", 0), "",
        "| metric | value |", "|---|---|",
    ]
    for k, v in metrics.items():
        if k != "category_confusion":
            lines.append(f"| {k} | {v} |")
    lines += ["", "## Run", "", "```json", json.dumps(stats, indent=2), "```", "",
              "## Per ticket", "",
              "| id | pred cat | gold cat | pred pri | gold pri | conf | esc | source | flags |",
              "|---|---|---|---|---|---|---|---|---|"]
    for o in outcomes:
        g = labels.get(o["id"], {})
        mark = lambda p, k: (p if not g else (p if p == g.get(k) else f"**{p}**"))
        lines.append(
            f"| {o['id']} | {mark(o['category'], 'category')} | {g.get('category', '-')} "
            f"| {mark(o['priority'], 'priority')} | {g.get('priority', '-')} "
            f"| {o['confidence']:.2f} | {'Y' if o['escalate'] else ''} | {o['source']} "
            f"| {', '.join(o['flags'])} |")
    lines += ["", "Bold = disagrees with the label. Unlabeled tickets show `-`.", ""]
    path.write_text("\n".join(lines))


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    s = load_settings()
    tickets = json.loads(s.tickets_path.read_text())
    labels = load_labels(s.labels_path)
    client = OpenAICompatClient(s.llm_base_url, s.llm_model, s.llm_api_key,
                                s.llm_timeout_s, s.llm_json_mode)
    print(f"Triaging {len(tickets)} tickets with {s.llm_model} @ {s.llm_base_url} "
          f"(concurrency {s.eval_concurrency})", flush=True)

    t0 = time.monotonic()

    def one(t):
        o = triage_ticket(t, client, max_attempts=s.llm_max_attempts,
                          escalate_below=s.escalate_below, api_key=s.llm_api_key,
                          consistency_check=s.consistency_check)
        g = labels.get(t["id"])
        verdict = "" if not g else (
            " ok" if (o["category"], o["priority"]) == (g["category"], g["priority"]) else
            f" (gold {g['category']}/{g['priority']})")
        print(f"  {o['id']}: {o['category']:<15} {o['priority']:<6} conf={o['confidence']:.2f}"
              f" {o['source']}{verdict}", flush=True)
        return o

    with ThreadPoolExecutor(max_workers=s.eval_concurrency) as pool:
        outcomes = list(pool.map(one, tickets))  # preserves input order
    wall = time.monotonic() - t0

    metrics = score(outcomes, labels)
    # Reference point: what the zero-LLM keyword fallback alone would score
    # (fixed priority "medium"). If the model can't beat this, that's a finding.
    baseline = score([{"id": t["id"], "category": fallback_category(t), "priority": "medium",
                       "escalate": True} for t in tickets], labels)
    metrics["baseline_keyword_category_accuracy"] = baseline["category_accuracy"]
    metrics["baseline_constant_medium_priority_agreement"] = baseline["priority_agreement"]
    stats = run_stats(outcomes, client.calls, wall)

    s.eval_dir.mkdir(parents=True, exist_ok=True)
    results = {
        "metrics": metrics,
        "predictions": [to_prediction(o) for o in outcomes],
        # Extra diagnostics, outside the required keys.
        "run": {**stats, "model": s.llm_model, "base_url": s.llm_base_url},
        "details": [{k: o[k] for k in ("id", "rationale", "source", "attempts", "flags",
                                       "escalate_reasons", "notes", "errors", "latency_ms")}
                    for o in outcomes],
    }
    (s.eval_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))
    write_report(s.eval_dir / "report.md", metrics, stats, outcomes, labels, s)

    print(f"\ncategory_accuracy={metrics['category_accuracy']}  "
          f"priority_agreement={metrics['priority_agreement']}  "
          f"(n={metrics['n_labeled']})")
    print(f"llm_calls={stats['llm_calls']}  sources={stats['source_counts']}  "
          f"escalated={stats['escalated']}/{stats['tickets']}")
    print(f"Wrote {s.eval_dir / 'results.json'} and {s.eval_dir / 'report.md'}")
    usable = sum(stats["source_counts"].get(k, 0) for k in ("llm", "llm_repaired"))
    if usable == 0:
        # Results were still written (all fallback), but this isn't a real eval.
        print("ERROR: the model produced no usable output for any ticket. "
              "Is LLM_BASE_URL reachable?", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
