.PHONY: setup run test eval docker docker-run secrets

PY ?= python3.12

setup:            ## create venv + install deps
	$(PY) -m venv .venv && .venv/bin/pip install -q -r requirements-dev.txt

secrets:          ## create a local secrets file to fill in
	@test -f .streamlit/secrets.toml || cp .streamlit/secrets.toml.example .streamlit/secrets.toml
	@echo "Edit .streamlit/secrets.toml and add your key"

run:              ## run the app locally
	.venv/bin/streamlit run app.py

test:             ## offline test suite (no network, no LLM)
	.venv/bin/python -m pytest -q tests

eval:             ## run agent evals against the real LLM (needs a key) -> evals/results.md
	.venv/bin/python -m evals.run_evals

docker:           ## build the container
	docker build -t saturday-planner .

docker-run:       ## run the container (reads LLM_API_KEY etc. from your shell)
	docker run --rm -p 8501:8501 -e LLM_API_KEY -e LLM_BASE_URL -e LLM_MODEL -e TAVILY_API_KEY saturday-planner
