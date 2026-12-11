# OCI Data Science — end-to-end NER demo

A runnable OCI blueprint: synthetic NER data → Data Science pipeline → Model
Catalog → DevOps-built container → FastAPI serving on a compute VM.

The managed Data Science Model Deployment path is blocked by a platform defect
in this trial tenancy, so the same code-only OCIR image is served with Podman on
a VM instead.

Live demo: <http://92.6.148.231:8080> (Swagger UI at `/docs`).

## Architecture

```
Data & model:   gen_data.py → Object Storage → DS pipeline → model tarball
                                                              │
                                                   register_model.py
                                                              ▼
                                              Model Catalog (artifact + versions)

Code & runtime: serving/build_repo → OCI DevOps → OCIR image → VM / FastAPI
Model delivery: model tarball in Object Storage → MODEL_URI (PAR) → container startup
```

The pipeline runs `prepare-data → train → evaluate` with CPU DistilBERT. The
Model Catalog stores the model artifact, versions and lineage. The VM
deliberately downloads a separate Object Storage copy through a time-limited
pre-authenticated request (PAR), so model rollout changes `MODEL_URI`, not the
image.

Latest evaluation: seqeval F1 = 1.0 on 30 held-out sentences
([`metrics_v6.json`](metrics_v6.json)). The demo is about the wiring, not model
quality.

## Setup from a fresh clone

This repository is a blueprint, not a one-command installer. It does not create
the OCI tenancy, project, bucket or IAM resources, and it contains no
credentials. In particular, `serving/api_config` is deliberately git-ignored, so
OCI scripts fail with `ConfigFileNotFound` until that file exists.

The scripts also contain resource OCIDs for the demo tenancy. To use another
tenancy, update the project, log-group, namespace and bucket constants; replace
or regenerate the local `*_ids.json` files as well.

### Local Python environment

The demo was tested with Python 3.12.

```bash
python -m venv .venv
source .venv/Scripts/activate   # Git Bash on Windows
# source .venv/bin/activate     # Linux/macOS
python -m pip install -r requirements.txt
```

`requirements.txt` covers the local control scripts only. Dependencies for
pipeline steps and the serving image are installed inside their remote runtime.

### OCI API configuration

Create an API signing key in OCI, then create `serving/api_config`:

```ini
[DEFAULT]
user=ocid1.user.oc1..<user-ocid>
fingerprint=<api-key-fingerprint>
tenancy=ocid1.tenancy.oc1..<tenancy-ocid>
region=eu-frankfurt-1
key_file=/absolute/path/to/serving/keys/oci_api_key.pem
```

Keep `key_file` absolute and valid on the machine running the scripts. Never
commit `serving/api_config`, `serving/keys/`, PAR URLs or auth tokens. Check the
profile without making an API call:

```bash
python -c "import oci; print(oci.config.from_file('serving/api_config')['region'])"
```

The optional OCI CLI commands in the serving runbook use the same file through
`--config-file`.

## Quick start

The following steps assume the setup above and that the demo OCI resources
already exist.

1. Generate the deterministic dataset (seed 42; 80 train / 30 validation
   sentences; BIO labels for PER, ORG, LOC and PRODUCT):

   ```bash
   python gen_data.py
   ```

2. Upload `train_data.jsonl` and `val_data.jsonl` to Object Storage:

   ```python
   import oci
   cfg = oci.config.from_file("serving/api_config")
   client = oci.object_storage.ObjectStorageClient(cfg)
   for local, split in (("train_data.jsonl", "train"), ("val_data.jsonl", "validation")):
       with open(local, "rb") as f:
           client.put_object("frlhgky6byd1", "ner-demo-data",
                             f"datasets/books-ner-dataset/{split}.jsonl", f)
   ```

3. Create the pipeline and upload its step artifact:

   ```bash
   python rebuild_pipeline.py
   ```

4. Run and monitor the pipeline:

   ```bash
   python run_pipeline.py
   ```

5. Register the trained model, its artifact and lineage under a version label:

   ```bash
   python register_model.py v1
   ```

For image builds, VM deployment and endpoint tests, see
[`serving/README.md`](serving/README.md).

## Repository layout

| Path | Purpose |
|---|---|
| `requirements.txt` | Local Python dependencies for the control scripts. |
| `gen_data.py` | Synthetic dataset generator. |
| `ner_step.py` | Pipeline step dispatched by `NER_ACTION`: prepare, train or evaluate. |
| `ner-artifact.zip` | Pipeline step artifact; rebuild after changing `ner_step.py`. |
| `rebuild_pipeline.py` | Creates a pipeline, uploads its artifact and writes `pipeline_ids.json`. |
| `run_pipeline.py` | Starts and monitors a run; `--run <ocid>` monitors an existing run. |
| `register_model.py` | Registers a version in the `ner-model` version set and attaches its artifact and lineage. |
| `train_data.jsonl`, `val_data.jsonl`, `metrics_v6.json` | Dataset and latest evaluation result. |
| `serving/` | FastAPI sources, DevOps build, VM runbook and smoke test. |

## Key implementation notes

### Authentication and IAM

Local scripts use the API-key profile in `serving/api_config`. Pipeline steps use
a **resource principal**, so step code needs no user credentials. The dynamic
group must include both run types:

```text
ANY {resource.type = 'datasciencejobrun', resource.type = 'datasciencepipelinerun'}
```

Grant that group object and bucket access to `ner-demo-data`, plus
`use log-content` for pipeline logs. OCIR pushes and DevOps git over HTTPS use a
separate OCI auth token; keep it in pipeline parameters or environment
variables.

### Data Science pipeline

- Steps are custom script steps configured through environment variables.
- Upload artifacts while the pipeline is CREATING: artifacts become immutable
  when it is ACTIVE. Rebuild the pipeline to change step code.
- Enable logging and grant `log-content` access. Steps also write
  `<action>-error.log` to Object Storage when an exception occurs.
- Install the CPU-only Torch wheel and pin `transformers<5`; large CUDA
  dependencies do not fit the small demo environment well.

### Model Catalog and serving

`register_model.py` uploads the trained artifact to Model Catalog and records
lineage in freeform tags. Reusing a version label is idempotent: the existing
model is reused and an existing artifact is not uploaded again.

Managed Model Deployment consumes the catalog artifact. The current VM instead
uses the Object Storage PAR as `MODEL_URI`; this avoids embedding OCI
credentials in the container and keeps model delivery independent of image
builds. See [`serving/README.md`](serving/README.md) for the runtime contract
and firewall requirements.

### DevOps and OCIR

The DevOps runner uses Podman. `build_spec.yaml` builds and pushes a code-only
image, with `OCIR_USERNAME` and `OCIR_TOKEN` supplied as build parameters. The
public OCIR repository allows anonymous pulls for this demo; use private
repositories and appropriate credentials for real workloads.

## Known tenancy limitations

Classic `SINGLE_MODEL` BYOC deployments fail during artifact bootstrap with:

```text
500 Errors occurred while bootstrapping the Model Deployment:
There has been error in downloading and unzipping model artifact.
```

The detailed error is available through
`DataScienceClient.list_work_request_errors(work_request_id)`. Repeated attempts
with different artifact and networking configurations failed the same way, so
this demo uses VM serving until the platform issue is resolved. The image still
follows the BYOC contract: HTTP on port 8080, a health endpoint and `curl` in the
image.

The trial tenancy also has zero user E4 quota, which blocks user E4 VMs and
Container Instances. Data Science service-side resources are separate and can
still run. The serving VM therefore uses `VM.Standard.E3.Flex`.

## Costs, security and cleanup

- Serving VM: E3.Flex, 1 OCPU / 8 GB, approximately $0.05/h.
- Clean up serving resources with `python serving/teardown_serving.py --yes`;
  this deletes the VM, network and PARs.
- Never commit `serving/api_config`, `serving/keys/`, `serving/par_ids.json`,
  PAR URLs or auth tokens. The PAR is a time-limited credential supplied only at
  container run time.
- Rotate any leaked credential immediately; deleting it from the current files
  does not remove it from git history.

## Verification

Run the live smoke test:

```bash
python serving/test_endpoint.py
```

Expected labels include `Alice` = PER, `Oracle` = ORG, `Frankfurt` = LOC and
`TensorFlow` = PRODUCT. To verify registration idempotency, run
`python register_model.py v1` again; it should reuse the model and skip the
artifact upload.
