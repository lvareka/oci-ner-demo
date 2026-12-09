FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TOKENIZERS_PARALLELISM=false

# curl is required both by OCI Data Science BYOC health checks and by the
# entrypoint that downloads the model at startup.
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir "transformers<5" fastapi "uvicorn[standard]" pydantic

# The image carries code only; the model is downloaded at startup (entrypoint.sh)
# so a new model version is a redeploy with a new MODEL_URI, not a rebuild.
WORKDIR /opt/app
COPY app.py /opt/app/app.py
COPY entrypoint.sh /opt/app/entrypoint.sh
RUN chmod +x /opt/app/entrypoint.sh

ENV MODEL_DIR=/opt/model/ner-model \
    PORT=8080
EXPOSE 8080

ENTRYPOINT ["/opt/app/entrypoint.sh"]
CMD ["python", "app.py"]
