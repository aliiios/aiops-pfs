
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY data/etl/requirements.txt /app/requirements.txt

RUN pip install --no-cache-dir \
    -r /app/requirements.txt

RUN groupadd --gid 10001 etl \
    && useradd --uid 10001 \
        --gid 10001 \
        --no-create-home \
        etl

COPY data/etl/*.py /app/data/etl/
COPY contracts/metric.yml /app/contracts/metric.yml

RUN chmod 755 /app /app/data /app/data/etl /app/contracts \
    && chmod 644 /app/data/etl/*.py \
        /app/contracts/metric.yml

USER 10001:10001

ENTRYPOINT ["python", "-m", "data.etl.main"]

CMD ["--interval", "60"]
