"""Promote the trained model into the Data Science Model Catalog.

This is the managed model registry: each run registers a new version of the
model in a version set, attaches the weights from Object Storage as the model
artifact, and records lineage metadata (dataset fingerprint, labels, template
version, metrics).

Reads evaluation/metrics.json and model/metadata.json from the bucket; if the
latter is missing (older pipeline runs) it derives labels + dataset MD5 from
prepared/train.jsonl instead.

Usage: python register_model.py [version-label]
"""

import datetime
import io
import json
import sys
from pathlib import Path

import oci
from oci.data_science.models import (
    CreateModelDetails,
    CreateModelVersionSetDetails,
)

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "serving" / "api_config"
REGISTRY_IDS = HERE / "model_registry_ids.json"

PROJECT = "ocid1.datascienceproject.oc1.eu-frankfurt-1.amaaaaaanr5f4cia2cwcd4khj25wxyab66ihzy7eass5t6ea4wcrnworaywa"
NAMESPACE = "frlhgky6byd1"
BUCKET = "ner-demo-data"
PREFIX = "datasets/books-ner-dataset"
VERSION_SET_NAME = "ner-model"
TEMPLATE_VERSION = "1.0.0"


def object_json(storage, object_name):
    """Fetch and parse a JSON object from the bucket."""
    resp = storage.get_object(NAMESPACE, BUCKET, object_name)
    return json.loads(resp.data.content)


def object_jsonl(storage, object_name):
    """Fetch a JSONL object and return a list of rows."""
    text = storage.get_object(NAMESPACE, BUCKET, object_name).data.content.decode()
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def object_exists(storage, object_name):
    try:
        storage.head_object(NAMESPACE, BUCKET, object_name)
        return True
    except oci.exceptions.ServiceError as e:
        if e.status == 404:
            return False
        raise


def main():
    cfg = oci.config.from_file(str(CONFIG))
    ds = oci.data_science.DataScienceClient(cfg)
    storage = oci.object_storage.ObjectStorageClient(cfg)

    version_label = sys.argv[1] if len(sys.argv) > 1 else datetime.datetime.now(
        datetime.timezone.utc
    ).strftime("%Y%m%d%H%M%S")

    metrics = object_json(storage, f"{PREFIX}/evaluation/metrics.json")
    if metrics.get("status") != "completed":
        sys.exit(f"Refusing to promote: metrics status={metrics.get('status')}")

    # Older runs predate model/metadata.json; derive the missing fields then.
    meta_name = f"{PREFIX}/model/metadata.json"
    if object_exists(storage, meta_name):
        meta = object_json(storage, meta_name)
    else:
        import hashlib

        train = object_jsonl(storage, f"{PREFIX}/prepared/train.jsonl")
        labels = sorted({str(l) for row in train for l in row["labels"]})
        meta = {
            "template_version": TEMPLATE_VERSION,
            "labels": labels,
            "dataset_md5": hashlib.md5(
                json.dumps(train, sort_keys=True).encode()
            ).hexdigest(),
        }

    # Find or create the version set that groups every version of this model.
    vs_id = None
    for vs in ds.list_model_version_sets(compartment_id=cfg["tenancy"]).data:
        if vs.name == VERSION_SET_NAME:
            vs_id = vs.id
            break
    if vs_id is None:
        vs_id = ds.create_model_version_set(
            CreateModelVersionSetDetails(
                compartment_id=cfg["tenancy"],
                project_id=PROJECT,
                name=VERSION_SET_NAME,
                description="NER demo model (distilbert, templated dataset)",
            )
        ).data.id
        print("Created model version set:", vs_id)

    # Reuse an existing version instead of duplicating on a re-run.
    model = None
    for m in ds.list_models(compartment_id=cfg["tenancy"], project_id=PROJECT).data:
        if m.display_name == f"ner-model-{version_label}":
            model = m
            break
    if model is None:
        model = ds.create_model(
            CreateModelDetails(
                compartment_id=cfg["tenancy"],
                project_id=PROJECT,
                display_name=f"ner-model-{version_label}",
                description="DistilBERT NER model, CPU inference",
                model_version_set_id=vs_id,
                version_label=version_label,
                freeform_tags={
                    "template_version": meta.get("template_version", ""),
                    "dataset_md5": meta.get("dataset_md5", ""),
                    "labels": ",".join(meta.get("labels", [])),
                    "seqeval_f1": str(metrics.get("seqeval_f1")),
                    "seqeval_precision": str(metrics.get("seqeval_precision")),
                    "seqeval_recall": str(metrics.get("seqeval_recall")),
                },
            )
        ).data
        print("Created model:", model.id)
    else:
        print("Reusing existing model:", model.id)
    print("MODEL_ID:", model.id, "version:", version_label, "state:", model.lifecycle_state)

    # Upload the weights from Object Storage. import_model_artifact returns a
    # spurious 404 on this tenancy, so use the direct upload route instead.
    # Skip when an artifact is already attached (idempotent re-run of a label).
    try:
        ds.head_model_artifact(model.id)
        print("Artifact already present; skipping upload.")
    except oci.exceptions.ServiceError as e:
        if e.status != 404:
            raise
        obj = storage.get_object(NAMESPACE, BUCKET, f"{PREFIX}/model/ner-model.tar.gz")
        print(f"Uploading artifact ({len(obj.data.content)} bytes) ...")
        ds.create_model_artifact(model.id, io.BytesIO(obj.data.content))
        print("Artifact uploaded.")

    REGISTRY_IDS.write_text(
        json.dumps(
            {
                "version_set_id": vs_id,
                "model_id": model.id,
                "version_label": version_label,
                "display_name": f"ner-model-{version_label}",
            },
            indent=2,
        )
    )
    print(f"Registry ids written to {REGISTRY_IDS.name}")


if __name__ == "__main__":
    try:
        main()
    except oci.exceptions.ServiceError as e:
        print("SERVICE_ERROR:", e.status, e.code, e.message)
        raise
