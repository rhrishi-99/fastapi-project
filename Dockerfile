FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

# Install dependencies first so this layer is cached until the lockfile changes
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --no-dev

# Copy only the app code (not .env, .venv or test.db)
COPY app/ ./app/
COPY main.py frontend.py ./

# 8000 = FastAPI backend, 8501 = Streamlit frontend
EXPOSE 8000 8501

# Run both in one container so the frontend can reach the backend at localhost:8000
CMD ["sh", "-c", "uvicorn app.app:app --host 0.0.0.0 --port 8000 & exec streamlit run frontend.py --server.address=0.0.0.0 --server.port=8501 --server.headless=true"]
