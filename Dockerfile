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


# The API serves reads and the chatbot; it never fetches a page, so it does not
# carry the browser. Keeping it out builds this image in seconds rather than
# minutes.
FROM base AS api
EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]


# Collection does need a browser: Nawy's new-launches page is JS-rendered.
FROM base AS worker
RUN pip install --no-cache-dir playwright && playwright install --with-deps chromium
CMD ["python", "-m", "pipeline.flows"]
