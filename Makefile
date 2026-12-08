# Stdlib-only Python (3.9+): nothing to install.
PYTHON ?= python3

.PHONY: run eval test mock clean

run:  ## Start the API + review-queue UI on http://127.0.0.1:8000
	$(PYTHON) -m triage.server

eval:  ## Triage all tickets with the configured model and write eval/results.json
	$(PYTHON) -m triage.evaluate

test:
	$(PYTHON) -m unittest discover -s tests -t . -v

mock:  ## Fake OpenAI-compatible LLM (with injected malformed output) on :11435
	$(PYTHON) scripts/mock_llm.py --port 11435

clean:
	rm -rf var __pycache__ */__pycache__
