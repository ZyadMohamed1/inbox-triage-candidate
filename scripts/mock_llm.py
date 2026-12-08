"""A fake OpenAI-compatible endpoint for offline development and demos.

    python3 scripts/mock_llm.py --port 11435 --bad-rate 0.3
    LLM_BASE_URL=http://127.0.0.1:11435/v1 make eval

It classifies by keyword and, at `--bad-rate`, returns the kinds of broken output
small models really produce (code fences, prose, wrong enum values, truncated
JSON) so the repair/retry path gets exercised. NOT a quality baseline.
"""
from __future__ import annotations

import argparse
import json
import random
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RULES = [("security", r"vulnerab|idor|hack"), ("billing", r"charg|refund|invoice|cancel|plan"),
         ("account", r"log ?in|password|invite|gdpr"), ("bug", r"crash|error|503|slow|fail|stopped"),
         ("feature_request", r"add|import|sso|support")]


def classify(text: str) -> dict:
    t = text.lower()
    cat = next((c for c, p in RULES if re.search(p, t)), "other")
    pri = "urgent" if re.search(r"production|urgent|503", t) else \
        "high" if re.search(r"blocked|locked|twice|deadline", t) else "medium"
    return {"rationale": "keyword mock", "category": cat, "priority": pri,
            "summary": "Mock summary of the customer's message.",
            "suggested_reply": "Thanks for reaching out - we're looking into this.",
            "confidence": round(random.uniform(0.4, 0.95), 2)}


def corrupt(obj: dict) -> str:
    kind = random.choice(["fence", "prose", "enum", "truncate", "pct", "missing"])
    if kind == "fence":
        return "```json\n" + json.dumps(obj) + "\n```"
    if kind == "prose":
        return "Sure! Here is the triage:\n" + json.dumps(obj) + "\nLet me know if..."
    if kind == "enum":
        return json.dumps({**obj, "category": "Technical Issue", "priority": "Critical"})
    if kind == "truncate":
        return json.dumps(obj)[:40]
    if kind == "pct":
        return json.dumps({**obj, "confidence": "85%", "Suggested Reply": obj["suggested_reply"]})
    return json.dumps({k: v for k, v in obj.items() if k != "summary"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=11435)
    ap.add_argument("--bad-rate", type=float, default=0.3)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    random.seed(args.seed)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            user = next(m["content"] for m in req["messages"] if m["role"] == "user")
            obj = classify(user)
            content = corrupt(obj) if random.random() < args.bad_rate else json.dumps(obj)
            body = json.dumps({"choices": [{"message": {"role": "assistant",
                                                         "content": content}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    print(f"mock LLM on http://127.0.0.1:{args.port}/v1", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), H).serve_forever()


if __name__ == "__main__":
    main()
