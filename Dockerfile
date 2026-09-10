FROM python:3.11-slim AS base

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

# Dependencies first, against an empty src, so editing a source file does not
# reinstall the whole dependency tree — that cost five minutes per one-line
# change. This layer rebuilds only when pyproject.toml does.
COPY pyproject.toml ./
RUN mkdir -p src && pip install --no-cache-dir -e .

# Then the real code, and a second editable install to rebuild the package
# mapping setuptools baked at install time — the step above discovered no
# packages, so without this nothing under src is importable. --no-deps keeps it
# to seconds: everything it needs is already in the layer above.
COPY src ./src
RUN pip install --no-cache-dir --no-deps -e .

COPY alembic.ini ./
COPY scripts ./scripts
COPY evals ./evals


# The API serves reads and the chatbot.
FROM base AS api
EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]


# Collection and the dedup pass. Nothing here fetches a page: both sources are
# read from the scraper project's database over SQL, so this is the same image
# as the API with a different entrypoint. It used to install Chromium for the
# crawling path, which cost minutes per build and several hundred megabytes.
FROM base AS worker
CMD ["python", "scripts/serve_flows.py"]
