FROM python:3.14-slim AS app
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY alembic.ini .
COPY migrations migrations
COPY seatline seatline
USER 10001
CMD ["sh", "-c", "python -m alembic upgrade head && exec uvicorn seatline.main:create_app --factory --host 0.0.0.0 --no-access-log"]

FROM app AS checks
USER root
COPY requirements-dev.txt .
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY tests tests
COPY pyproject.toml .
USER 10001
ENV RUFF_NO_CACHE=true
CMD ["sh", "-c", "ruff check && ruff format --check && python -m pytest -p no:cacheprovider -q"]
