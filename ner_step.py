"""Pipeline step entrypoint for prepare / train / evaluate.

One artifact serves all three pipeline steps; OCI sets NER_ACTION to select the
function to run. Steps exchange data only through Object Storage:

  <prefix>/train.jsonl, <prefix>/validation.jsonl   raw inputs
  <prefix>/prepared/{train,validation}.jsonl        output of prepare()
  <prefix>/model/ner-model.tar.gz                   output of train()
  <prefix>/model/metadata.json                      lineage metadata from train()
  <prefix>/evaluation/metrics.json                  output of evaluate()
  <prefix>/logs/<action>-error.log                  failure traceback

Env: NER_ACTION (required), OCI_NAMESPACE, OCI_BUCKET, OCI_PREFIX.
"""

import os
import sys
import json
import hashlib
import datetime
import subprocess
import traceback
from pathlib import Path

PREFIX_DEFAULT = "datasets/books-ner-dataset"


def log(msg):
    print(msg, flush=True)


def md5_file(path):
    """Hex MD5 of a local file, used to fingerprint the training dataset."""
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def install(packages, index_url=None):
    cmd = [
        sys.executable, "-m", "pip", "install", "--quiet", "--no-cache-dir",
    ]
    if index_url:
        cmd += ["--index-url", index_url]
    cmd += list(packages)
    log("pip install: " + " ".join(cmd))
    subprocess.check_call(cmd)


def install_cpu_torch():
    # CPU-only wheel is ~200MB vs the default CUDA wheel which is ~2GB and
    # frequently times out or exhausts time on small pipeline shapes.
    install(["torch"], index_url="https://download.pytorch.org/whl/cpu")


def storage_client():
    import oci
    signer = oci.auth.signers.get_resource_principals_signer()
    return oci.object_storage.ObjectStorageClient(config={}, signer=signer)


def upload(local_file, namespace, bucket, object_name):
    client = storage_client()
    with open(local_file, "rb") as f:
        client.put_object(namespace, bucket, object_name, f)
    log("Uploaded: " + object_name)


def download(namespace, bucket, object_name, local_file):
    client = storage_client()
    response = client.get_object(namespace, bucket, object_name)
    Path(local_file).write_bytes(response.data.content)
    log("Downloaded: " + object_name)


def env():
    namespace = os.environ["OCI_NAMESPACE"]
    bucket = os.environ["OCI_BUCKET"]
    prefix = os.environ.get("OCI_PREFIX", PREFIX_DEFAULT)
    return namespace, bucket, prefix


def read_jsonl(local_file):
    """Parse JSONL into {tokens, labels}; accepts common key aliases (e.g. ner_tags)."""
    rows = []
    with open(local_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            tokens = row.get("tokens") or row.get("words")
            labels = row.get("labels") or row.get("ner_tags") or row.get("tags")
            if tokens is None or labels is None:
                raise RuntimeError(
                    f"Unexpected schema in {local_file}: {list(row.keys())}"
                )
            rows.append({"tokens": list(tokens), "labels": list(labels)})
    return rows


def prepare():
    """Download raw splits, normalize them, upload to <prefix>/prepared/."""
    install(["oci"])

    namespace, bucket, prefix = env()

    for split in ("train", "validation"):
        object_name = f"{prefix}/{split}.jsonl"
        local_file = f"/tmp/{split}.jsonl"
        download(namespace, bucket, object_name, local_file)
        rows = read_jsonl(local_file)

        prepared = f"/tmp/prepared-{split}.jsonl"
        with open(prepared, "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")

        upload(prepared, namespace, bucket, f"{prefix}/prepared/{split}.jsonl")

    log("Data preparation completed.")


def train():
    """Fine-tune distilbert on prepared/train.jsonl and upload the model tar.gz.

    The label set is derived from the data, so the saved model config is
    self-describing for serving.
    """
    install_cpu_torch()
    install(["oci", "transformers<5", "datasets", "accelerate"])

    from transformers import (
        AutoTokenizer,
        AutoModelForTokenClassification,
        TrainingArguments,
        Trainer,
        DataCollatorForTokenClassification,
    )
    from datasets import Dataset

    namespace, bucket, prefix = env()

    local_train = "/tmp/train.jsonl"
    download(namespace, bucket, f"{prefix}/prepared/train.jsonl", local_train)
    rows = read_jsonl(local_train)
    log(f"Training examples: {len(rows)}")

    label_values = sorted({
        str(label) for row in rows for label in row["labels"]
    })
    label_to_id = {label: i for i, label in enumerate(label_values)}
    id_to_label = {i: label for label, i in label_to_id.items()}

    log("Labels: " + repr(label_values))

    tokenizer = AutoTokenizer.from_pretrained("distilbert-base-uncased")

    def tokenize(batch):
        encoded = tokenizer(
            batch["tokens"], truncation=True, is_split_into_words=True
        )
        all_labels = []
        for i, labels in enumerate(batch["labels"]):
            word_ids = encoded.word_ids(batch_index=i)
            previous = None
            label_ids = []
            for word_id in word_ids:
                if word_id is None:
                    label_ids.append(-100)
                elif word_id != previous:
                    # Only the first subword of a word carries its label;
                    # -100 is the Hugging Face ignore index for the rest.
                    label_ids.append(label_to_id[str(labels[word_id])])
                else:
                    label_ids.append(-100)
                previous = word_id
            all_labels.append(label_ids)
        encoded["labels"] = all_labels
        return encoded

    dataset = Dataset.from_list(rows).map(
        tokenize, batched=True, remove_columns=["tokens", "labels"]
    )

    model = AutoModelForTokenClassification.from_pretrained(
        "distilbert-base-uncased",
        num_labels=len(label_values),
        id2label=id_to_label,
        label2id=label_to_id,
    )

    args = TrainingArguments(
        output_dir="/tmp/ner-checkpoints",
        num_train_epochs=15,
        per_device_train_batch_size=8,
        learning_rate=5e-5,
        logging_steps=5,
        save_strategy="no",
        report_to=[],
    )

    data_collator = DataCollatorForTokenClassification(tokenizer=tokenizer)
    trainer = Trainer(
        model=model,
        args=args,
        train_dataset=dataset,
        data_collator=data_collator,
    )
    trainer.train()

    trainer.save_model("/tmp/ner-model")
    tokenizer.save_pretrained("/tmp/ner-model")

    import tarfile

    archive = "/tmp/ner-model.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add("/tmp/ner-model", arcname="ner-model")

    upload(archive, namespace, bucket, f"{prefix}/model/ner-model.tar.gz")

    # Publish model metadata alongside the weights so promotion into the model
    # registry (register_model.py) can attach lineage without re-deriving it.
    meta = {
        "template_version": "1.0.0",
        "labels": label_values,
        "dataset_md5": md5_file(local_train),
        "model_size_bytes": Path(archive).stat().st_size,
        "trained_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    meta_path = "/tmp/metadata.json"
    Path(meta_path).write_text(json.dumps(meta, indent=2))
    upload(meta_path, namespace, bucket, f"{prefix}/model/metadata.json")
    log("Training completed.")


def evaluate():
    """Score the trained model on the validation split; upload metrics.json."""
    install_cpu_torch()
    install(["oci", "transformers<5", "seqeval"])

    from transformers import AutoTokenizer, AutoModelForTokenClassification
    from seqeval.metrics import precision_score, recall_score, f1_score, classification_report
    import torch

    namespace, bucket, prefix = env()

    local_eval = "/tmp/validation.jsonl"
    download(namespace, bucket, f"{prefix}/prepared/validation.jsonl", local_eval)
    rows = read_jsonl(local_eval)
    log(f"Evaluation examples: {len(rows)}")

    import tarfile

    model_archive = "/tmp/ner-model.tar.gz"
    download(namespace, bucket, f"{prefix}/model/ner-model.tar.gz", model_archive)
    with tarfile.open(model_archive, "r:gz") as tar:
        tar.extractall("/tmp")

    model = AutoModelForTokenClassification.from_pretrained("/tmp/ner-model")
    tokenizer = AutoTokenizer.from_pretrained("/tmp/ner-model")
    id2label = {str(k): v for k, v in model.config.id2label.items()}

    true_labels = []
    pred_labels = []

    for row in rows:
        tokens = row["tokens"]
        gold = [str(label) for label in row["labels"]]
        enc = tokenizer(
            tokens, truncation=True, is_split_into_words=True, return_tensors="pt"
        )
        word_ids = enc.word_ids(batch_index=0)
        with torch.no_grad():
            outputs = model(**enc)
        preds = outputs.logits.argmax(-1)[0].tolist()

        aligned = []
        previous = None
        for word_id, pred in zip(word_ids, preds):
            if word_id is None:
                continue
            if word_id != previous:
                aligned.append(id2label[str(pred)])
            previous = word_id

        n = min(len(gold), len(aligned))
        true_labels.append(gold[:n])
        pred_labels.append(aligned[:n])

    metrics = {
        "evaluation_examples": len(rows),
        "seqeval_precision": precision_score(true_labels, pred_labels),
        "seqeval_recall": recall_score(true_labels, pred_labels),
        "seqeval_f1": f1_score(true_labels, pred_labels),
        "status": "completed",
    }

    local_metrics = "/tmp/metrics.json"
    Path(local_metrics).write_text(json.dumps(metrics, indent=2))
    upload(local_metrics, namespace, bucket, f"{prefix}/evaluation/metrics.json")

    log(json.dumps(metrics, indent=2))
    log(classification_report(true_labels, pred_labels))


def report_error(action, tb):
    """Best-effort upload of the traceback so failures are visible in the bucket."""
    try:
        namespace, bucket, prefix = env()
        Path("/tmp/error.log").write_text(tb)
        upload("/tmp/error.log", namespace, bucket, f"{prefix}/logs/{action}-error.log")
    except Exception:
        pass  # keep the original exception intact


def main():
    # OCI runs the same artifact for every step; NER_ACTION picks the function.
    action = os.environ.get("NER_ACTION")
    try:
        if action == "prepare":
            prepare()
        elif action == "train":
            train()
        elif action == "evaluate":
            evaluate()
        else:
            raise RuntimeError("NER_ACTION must be prepare, train, or evaluate")
    except Exception:
        tb = traceback.format_exc()
        log(tb)
        report_error(action, tb)
        raise


if __name__ == "__main__":
    main()
