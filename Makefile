# Repro Agent — single-command entry points.
# Everything here must work on a normal Linux machine with Docker and Python 3.11+.
PYTHON ?= python3
PIP ?= $(PYTHON) -m pip
VENV ?= .venv
SRC := src/repro_agent

.DEFAULT_GOAL := help

.PHONY: help setup test lint demo demo-lite traps traps-official eval soak \
        verify-docker record-cassettes audit-verify kill-test package clean mypy \
        dashboard

help:  ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

setup:  ## Install Python dependencies (venv if available, else user install)
	$(PIP) install -r requirements.lock
	$(PYTHON) -m pip show repro-agent >/dev/null 2>&1 || $(PIP) install -e .

test:  ## Run the full test suite (unit + integration)
	$(PYTHON) -m pytest tests/ -q

lint:  ## ruff + mypy
	$(PYTHON) -m ruff check $(SRC) tests traps eval
	$(PYTHON) -m mypy $(SRC)

demo:  ## One complete unattended run (replay if cassettes exist, else labelled fallback)
	$(PYTHON) -m repro_agent.cli demo

demo-lite:  ## Keyless deterministic run with the rules-based fallback (no LLM at all)
	LLM_MODE=off $(PYTHON) -m repro_agent.cli demo

traps:  ## Run the own-case trap suite and commit-ready results into traps/results/
	$(PYTHON) -m repro_agent.cli traps

traps-official:  ## Run cases dropped into traps/official/ (needs the official Trap Pack)
	$(PYTHON) -m repro_agent.cli traps --official

eval:  ## Run the evaluation harness and (re)generate the metrics table
	$(PYTHON) -m repro_agent.cli eval

soak:  ## Feed ~20 mixed incidents back to back and report on stability
	$(PYTHON) -m repro_agent.cli soak

verify-docker:  ## Build the pinned sandbox image (needs Docker; human verification step)
	docker build -t repro-agent-sandbox -f sandbox/Dockerfile sandbox/
	@echo "Sandbox image built. Run the demo with SANDBOX_BACKEND=docker to verify end to end."

record-cassettes:  ## Record real LLM responses into llm_cassettes/ (needs an API key)
	LLM_MODE=record $(PYTHON) -m repro_agent.cli demo

audit-verify:  ## Verify the hash chain of the audit logs
	$(PYTHON) -m repro_agent.cli audit verify

kill-test:  ## Measure that the kill switch stops an incident in under 5 seconds
	$(PYTHON) -m repro_agent.cli kill --self-test

dashboard:  ## Run the live monitoring dashboard (FastAPI + SSE)
	$(PYTHON) -m repro_agent.cli dashboard --host 0.0.0.0 --port 8000

package:  ## Build repro-agent.zip for submission
	$(PYTHON) -m repro_agent.cli package

mypy:  ## mypy only
	$(PYTHON) -m mypy $(SRC)

clean:  ## Remove generated state
	rm -rf state demo-run out build dist *.egg-info .pytest_cache .mypy_cache .ruff_cache
