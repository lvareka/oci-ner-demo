FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TOKENIZERS_PARALLELISM=false

# curl is required by OCI Data Science BYOC health checks.
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir "transformers<5" fastapi "uvicorn[standard]" pydantic

WORKDIR /opt/app
COPY app.py /opt/app/app.py
COPY model /opt/model/ner-model

ENV MODEL_DIR=/opt/model/ner-model \
    PORT=8080
EXPOSE 8080

CMD ["python", "app.py"]
