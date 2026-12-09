"""NER serving API: GET /health and POST /predict.

The model is downloaded into MODEL_DIR by entrypoint.sh at startup (from the
MODEL_URI pre-authenticated request); the image carries code only. Offline
flags are set before transformers is imported so the container never calls the
Hugging Face Hub.
"""

import os

# Must be set before transformers is imported to take effect.
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import torch
import uvicorn
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from transformers import AutoModelForTokenClassification, AutoTokenizer

MODEL_DIR = os.environ.get("MODEL_DIR", "/opt/model/ner-model")
if not os.path.isfile(os.path.join(MODEL_DIR, "config.json")):
    raise RuntimeError(f"No model files at {MODEL_DIR} (set MODEL_DIR)")

tokenizer = AutoTokenizer.from_pretrained(MODEL_DIR)
model = AutoModelForTokenClassification.from_pretrained(MODEL_DIR)
model.eval()
ID2LABEL = model.config.id2label

app = FastAPI(title="NER serving")


class PredictRequest(BaseModel):
    # Pre-filled in Swagger UI ("Try it out") so the demo runs with one click.
    text: str = "Alice deployed TensorFlow at Oracle in Frankfurt ."


@app.get("/", include_in_schema=False)
def root():
    """Redirect the bare URL to the interactive Swagger UI."""
    return RedirectResponse(url="/docs")


@app.get("/health")
def health():
    return {"status": "ok"}


def _predict(text):
    """Tag words, keep the first-subword label, merge B-/I- runs into entities."""
    words = text.split()
    if not words:
        return {"text": text, "entities": [], "count": 0}
    enc = tokenizer(words, is_split_into_words=True, return_tensors="pt", truncation=True)
    with torch.no_grad():
        logits = model(**enc).logits[0]
    preds = logits.argmax(-1).tolist()
    word_ids = enc.word_ids()

    first_label = {}
    for i, wid in enumerate(word_ids):
        if wid is None:
            continue
        if wid not in first_label:
            first_label[wid] = ID2LABEL[preds[i]]

    entities = []
    current = None
    for wid in sorted(first_label):
        label = first_label[wid]
        if label.startswith("B-"):
            if current:
                entities.append(current)
            current = {"text": words[wid], "label": label[2:]}
        elif label.startswith("I-") and current and current["label"] == label[2:]:
            current["text"] += " " + words[wid]
        else:
            if current:
                entities.append(current)
                current = None
    if current:
        entities.append(current)
    return {"text": text, "entities": entities, "count": len(entities)}


@app.post("/predict")
def predict(req: PredictRequest):
    return _predict(req.text)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
