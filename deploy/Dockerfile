FROM python:3.12-slim AS base
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN useradd -r -m -u 10001 cairn
WORKDIR /app
COPY backend/pyproject.toml backend/
COPY backend/cairn backend/cairn

# The agent image does not contain the simulator, a ClickHouse writer credential, or an embedded engine.
FROM base AS agent
RUN pip install -e backend
COPY knowledge knowledge
USER cairn
CMD ["uvicorn", "cairn.api:app", "--host", "0.0.0.0", "--port", "8000"]

FROM base AS sim
RUN pip install -e "backend[sim]"
COPY data_sim data_sim
ENV PYTHONPATH=/app/data_sim
USER cairn
CMD ["uvicorn", "cairn_sim.app:app", "--host", "0.0.0.0", "--port", "8001"]
