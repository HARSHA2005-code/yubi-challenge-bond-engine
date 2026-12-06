FROM python:3.12.8-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

COPY pyproject.toml README.md SUBMISSION.md Makefile ./
COPY src/ ./src/
COPY tests/ ./tests/
COPY data/ ./data/

# Verify unit and invariant suite cleanly inside the pinned container image
RUN python -m unittest discover -s tests -v

CMD ["python", "-m", "bond_engine", "run"]
