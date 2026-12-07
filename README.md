# NER demo — OCI Data Science pipeline

Synthetic NER dataset + OCI Data Science pipeline that trains a DistilBERT
token-classification model (`PER`, `ORG`, `LOC`, `PRODUCT`) and evaluates it
with seqeval. Result of the last run: precision / recall / F1 = 1.0 on 30
validation sentences.

HTTP serving of the trained model is documented in
[`serving/README.md`](serving/README.md) and runs at
<http://92.6.148.231:8080>.

## Architecture

```
gen_data.py ──> train_data.jsonl / val_data.jsonl ──> Object Storage
                                                     (bucket ner-demo-data,
                                                      prefix datasets/books-ner-dataset/)
                                                              |
ner_step.py + entrypoint ──> ner-artifact.zip ──> step artifact │
                                                              v
OCI Data Science pipeline: prepare-data -> train -> evaluate
  prepare-data : copies train/validation JSONL to prepared/
  train        : distilbert-base-uncased, 15 epochs, batch 8, CPU torch
                 -> model/ner-model.tar.gz in the bucket
  evaluate     : seqeval on prepared/validation.jsonl
                 -> evaluation/metrics.json in the bucket
```

Pipeline steps run as resource principal (`datasciencepipelinerun` /
`datasciencejobrun`), so they use the instance's resource principal — no
credentials are stored in the step code.

## Files

| Path | Purpose |
|---|---|
| `gen_data.py` | Deterministic synthetic dataset generator (seed 42, 80 train / 30 val templated sentences). Writes next to the script. |
| `ner_step.py` | Pipeline step implementation: `NER_ACTION` = prepare / train / evaluate. Installs its own dependencies (CPU torch wheel, transformers<5). |
| `ner-artifact.zip` | Step artifact (contains `ner_step.py`); uploaded to each step during pipeline creation. |
| `rebuild_pipeline.py` | Creates a new pipeline and uploads the step artifact while it is CREATING. Writes `pipeline_ids.json`. |
| `run_pipeline.py` | Creates a pipeline run and monitors it (or `--run <ocid>` to monitor an existing run). Exit code 0 = SUCCEEDED. |
| `pipeline_ids.json` | OCID of the current pipeline (v6). Overwritten by `rebuild_pipeline.py`. |
| `train_data.jsonl`, `val_data.jsonl` | Generated dataset (uploaded to the bucket). |
| `metrics_v6.json` | Evaluation result of the last run (F1 = 1.0). |

## Run the pipeline

```bash
python gen_data.py                 # regenerate dataset (deterministic)
# upload both JSONL files to the bucket, see below
python rebuild_pipeline.py         # new pipeline (artifacts are immutable once ACTIVE)
python run_pipeline.py             # create run + monitor, exit code reflects result
```

Upload the dataset (one-time, or after regenerating):

```python
import oci
cfg = oci.config.from_file("serving/api_config")
c = oci.object_storage.ObjectStorageClient(cfg)
for local, split in (("train_data.jsonl", "train"), ("val_data.jsonl", "validation")):
    with open(local, "rb") as f:
        c.put_object("frlhgky6byd1", "ner-demo-data",
                     f"datasets/books-ner-dataset/{split}.jsonl", f)
```

`rebuild_pipeline.py` uploads the existing `ner-artifact.zip`. If you change
`ner_step.py`, rebuild the ZIP first (entry point `ner_step.py` at the ZIP root).

## Prerequisites (created once in the tenancy)

- Dynamic group covering the data science resource principals:
  `resource.type = 'datasciencejobrun'` **and** `resource.type =
  'datasciencepipelinerun'` (pipeline steps fail without the second type).
- Policy statements:

  ```
  Allow dynamic-group DataScienceJobRuns to manage objects in tenancy where all {target.bucket.name = 'ner-demo-data'}
  Allow dynamic-group DataScienceJobRuns to use buckets in tenancy where all {target.bucket.name = 'ner-demo-data'}
  Allow dynamic-group DataScienceJobRuns to use log-content in tenancy
  ```

- Log group for step logs: `ocid1.loggroup.oc1.eu-frankfurt-1.amaaaaaanr5f4ciawpz2yibod4yqjforwt52whshko4nr3lsntk3gsjndqda`
- Object Storage namespace `frlhgky6byd1`, bucket `ner-demo-data`.

## Self-test

After a run, read the evaluation metrics from the bucket:

```python
import oci
cfg = oci.config.from_file("serving/api_config")
c = oci.object_storage.ObjectStorageClient(cfg)
print(c.get_object("frlhgky6byd1", "ner-demo-data",
                   "datasets/books-ner-dataset/evaluation/metrics.json").data.content.decode())
```

Expected: `{"evaluation_examples": 30, "seqeval_precision": 1.0,
"seqeval_recall": 1.0, "seqeval_f1": 1.0, "status": "completed"}`.

If F1 is 0.0 the dataset or label alignment is wrong — not the pipeline
infrastructure. Step logs: `logging-search search-logs` with the full log path
(a bare log OCID returns 404); steps also write `<action>-error.log` to
`logs/` in the bucket on exceptions.

## Notes

- Auth for local scripts: `serving/api_config` (OCI API signing key). Session
  tokens were used for initial setup only and expire after ~1 h.
- Trial quota: pipeline steps use Data Science service-side E4 quota, so they
  run even though `standard-e4-*-count` for user compute is 0 in this tenancy.
- Pipelines v1–v5 in the tenancy are superseded iterations kept only as history.
