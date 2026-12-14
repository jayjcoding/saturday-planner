# Works on Render, Railway, Fly.io, Google Cloud Run, Hugging Face Spaces (Docker SDK) — anything that runs a container.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PORT=8501
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY agent ./agent
COPY ui ./ui
COPY data ./data
COPY .streamlit/config.toml ./.streamlit/config.toml
COPY app.py .

RUN useradd -m appuser && chown -R appuser /app
USER appuser

EXPOSE 8501
HEALTHCHECK CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://localhost:{os.environ.get(\"PORT\",\"8501\")}/_stcore/health')"
# Secrets come from env vars: LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, TAVILY_API_KEY
CMD streamlit run app.py --server.port=${PORT} --server.address=0.0.0.0
