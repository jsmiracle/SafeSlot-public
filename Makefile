# SafeSlot — make start (실행) · make check (검증). Python 3.12, macOS / Linux (Windows: WSL).
# The first target that needs it creates .venv and installs the pinned requirements (again only when they change).

PY        ?= .venv/bin/python
PYTHON312 ?= python3.12
HOST      ?= 127.0.0.1
PORT      ?= 8000
OUT       ?= /tmp/safeslot_eval
DEPS      := .venv/.installed

.NOTPARALLEL:
.PHONY: help start check check-quick install test eval all

help:
	@echo "make start        install on first run, then API + web UI on http://$(HOST):$(PORT)"
	@echo "make check        frozen hash -> evaluation re-run -> verdicts vs results/latest -> whole pytest (~8 min)"
	@echo "make check-quick  the same without pytest (~1-2 min)"
	@echo "make test         whole pytest suite"
	@echo "make eval         evaluation only, into OUT (default $(OUT))"
	@echo "make all          every suite (security, ablation, fuzz, redteam, leak) into OUT (slowest)"

$(PY):
	@command -v $(PYTHON312) >/dev/null 2>&1 || { \
	  echo "Python 3.12 is required ($(PYTHON312) not found)."; \
	  echo "  macOS: brew install python@3.12   Ubuntu: sudo apt install python3.12 python3.12-venv"; \
	  echo "  or point to it: make start PYTHON312=/path/to/python3.12"; exit 1; }
	$(PYTHON312) -m venv .venv

$(DEPS): requirements.txt requirements-runtime.txt | $(PY)
	$(PY) -m pip install -r requirements.txt
	@touch $@

install: $(PY)
	$(PY) -m pip install -r requirements.txt
	@touch $(DEPS)

start: $(DEPS)
	@echo ""
	@echo "  SafeSlot  ->  http://$(HOST):$(PORT)   (stop: Ctrl+C)"
	@echo ""
	$(PY) -m uvicorn safeslot.api.app:app --host $(HOST) --port $(PORT)

check: $(DEPS)
	$(PY) scripts/check.py

check-quick: $(DEPS)
	$(PY) scripts/check.py --quick

test: $(DEPS)
	$(PY) -m pytest -q tests

eval: $(DEPS)
	$(PY) -m safeslot.eval eval --out $(OUT)

all: $(DEPS)
	$(PY) -m safeslot.eval all --out $(OUT)
