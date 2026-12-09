#!/usr/bin/env bash
# Download the model (a tar.gz of model files) into MODEL_DIR when missing,
# then hand control to the app. MODEL_URI is a pre-authenticated request URL
# (PAR) for the model object in Object Storage; it is passed at run time and
# never baked into the image.
set -euo pipefail

MODEL_DIR="${MODEL_DIR:-/opt/model/ner-model}"

if [ ! -f "$MODEL_DIR/config.json" ]; then
  if [ -z "${MODEL_URI:-}" ]; then
    echo "No model at $MODEL_DIR and MODEL_URI is not set" >&2
    exit 1
  fi
  mkdir -p "$MODEL_DIR"
  echo "Downloading model ..."
  curl -fsSL "$MODEL_URI" -o /tmp/ner-model.tar.gz
  tar xzf /tmp/ner-model.tar.gz -C "$MODEL_DIR" --strip-components=1
  echo "Model files:"; ls -la "$MODEL_DIR"
fi

exec "$@"
