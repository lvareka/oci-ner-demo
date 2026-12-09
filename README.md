# OCI Data Science — end-to-end NER demo (blueprint)

A complete, runnable end-to-end ML project on OCI Data Science, written as a
blueprint for larger projects: synthetic NER dataset -> Data Science pipeline
(prepare / train / evaluate) -> model artifact -> container image built by OCI
DevOps -> model served over HTTP.

It also records what did **not** work — OCI Data Science Model Deployment fails
in this tenancy due to a platform defect — and the working alternative, so the
lessons transfer to the next project.

Live demo: <http://92.6.148.231:8080> (Swagger UI at `/docs`).

## What it demonstrates

```
gen_data.py ──► train/val JSONL ──► Object Storage (bucket ner-demo-data)
                                             │
DS pipeline (custom script steps)            ▼
  prepare-data ─► train ─► evaluate     steps read/write the bucket
  CPU distilbert, 15 epochs             as resource principal
        │
        ▼  model/ner-model.tar.gz + metadata.json
Model Catalog (register_model.py) ──► version set "ner-model" + version labels
        │                                  (weights stay in Object Storage)
        ▼  MODEL_URI (pre-authenticated request)
OCI DevOps build (Podman) ──► OCIR  fra.ocir.io/frlhgky6byd1/ner-serving:v5
        │                                  (image = code only, no model)
        ▼
Compute VM (Podman, :8080) ──► FastAPI /health, /predict
        (entrypoint downloads the model at startup from MODEL_URI)
```

Last pipeline run: seqeval F1 = 1.0 on 30 held-out sentences
([`metrics_v6.json`](metrics_v6.json)). Model quality is not the point — the
wiring is.

## Quick start

1. `python gen_data.py` — deterministic dataset (seed 42, 80 train / 30 val
   templated sentences; BIO labels for PER, ORG, LOC, PRODUCT).
2. Upload `train_data.jsonl` / `val_data.jsonl` to the bucket (one-time, or on
   every dataset change):

   ```python
   import oci
   cfg = oci.config.from_file("serving/api_config")
   c = oci.object_storage.ObjectStorageClient(cfg)
   for local, split in (("train_data.jsonl", "train"), ("val_data.jsonl", "validation")):
       with open(local, "rb") as f:
           c.put_object("frlhgky6byd1", "ner-demo-data",
                        f"datasets/books-ner-dataset/{split}.jsonl", f)
   ```

3. `python rebuild_pipeline.py` — creates a pipeline, uploads the step artifact,
   writes `pipeline_ids.json`.
4. `python run_pipeline.py` — starts a run and monitors it; exit code 0 only on
   SUCCEEDED.
5. `python register_model.py v1` — promotes the trained model into the Model
   Catalog (version set + version label + artifact + lineage). Writes
   `model_registry_ids.json`.

Serving (image build, deploy, test) is in [`serving/README.md`](serving/README.md).

## Repository layout

| Path | Purpose |
|---|---|
| `gen_data.py` | Deterministic synthetic dataset generator (writes next to the script). |
| `ner_step.py` | Pipeline step code: `NER_ACTION` = prepare / train / evaluate; installs CPU torch and pins `transformers<5`. |
| `ner-artifact.zip` | Step artifact (`ner_step.py` at the ZIP root). Rebuild it whenever `ner_step.py` changes. |
| `rebuild_pipeline.py` | New pipeline + artifact upload (artifacts are immutable once ACTIVE). Writes `pipeline_ids.json`. |
| `run_pipeline.py` | Create + monitor a run, or `--run <ocid>` to monitor an existing one. |
| `register_model.py` | Promotes a trained model into the Model Catalog: version set `ner-model`, version label, lineage tags, artifact upload. Writes `model_registry_ids.json`. |
| `train_data.jsonl`, `val_data.jsonl`, `metrics_v6.json` | Dataset and last evaluation result. |
| `serving/` | Container sources, DevOps build, VM runbook, smoke test. |

## Transferable OCI Data Science knowledge

### Authentication

- Two mechanisms work: an **API signing key** profile (recommended for scripts —
  long-lived) and a **session token** (`oci session authenticate`; expires after
  ~1 hour; fine for interactive use only).
- After uploading a new API key, expect 401 for ~1 minute while IAM propagates.
- Pipeline/job steps run as **resource principal** — no credentials in step
  code. The dynamic group must cover the resource types.
- An **auth token** (Customer secret key) is a different credential: needed for
  OCIR push (`docker/podman login`) and DevOps git over HTTPS.

### Data Science pipelines

IAM prerequisites (created once):

```
# dynamic group — pipeline steps fail if the second type is missing
ANY {resource.type = 'datasciencejobrun', resource.type = 'datasciencepipelinerun'}

# policies for the bucket used by the steps
Allow dynamic-group DataScienceJobRuns to manage objects in tenancy where all {target.bucket.name = 'ner-demo-data'}
Allow dynamic-group DataScienceJobRuns to use buckets in tenancy where all {target.bucket.name = 'ner-demo-data'}
Allow dynamic-group DataScienceJobRuns to use log-content in tenancy
```

- Steps are **custom script steps**: a ZIP artifact, entry point via
  `PIPELINE_STEP_RUN_ENTRYPOINT`, environment variables for parameters (here
  `NER_ACTION`).
- **Step artifacts are immutable once the pipeline is ACTIVE.** Upload while
  the pipeline is CREATING (`create_step_artifact` with
  `content_disposition='attachment; filename="artifact.zip"'`); to change step
  code, build a new pipeline.
- Step logs require both `log_configuration_details` on the pipeline and the
  `use log-content` permission. Read them with `logging-search search-logs`
  using the **full log path** (a bare log OCID returns 404). Logs can stay
  empty — make steps self-diagnosing and write `<action>-error.log` to Object
  Storage on exceptions (this repo does).
- Install the **CPU-only torch wheel** (`--index-url
  https://download.pytorch.org/whl/cpu`) and pin `transformers<5`; the default
  CUDA wheel is ~2 GB and often exceeds small shapes' time/disk.
- `F1 = 0.0` almost always means a dataset/label-alignment problem, not
  infrastructure. Check the BIO tags first.

### Model catalog and Model Deployment

- Creating a model is instant and the model is ACTIVE even without an artifact;
  attaching the artifact is a separate call (direct upload, or import from
  Object Storage). **A deployment always requires an artifact** — an
  artifact-less model is rejected with `Model Artifact not found`.
- The **Model Catalog is the managed model registry**: a version set groups
  versions (labels) of the same model; promotion is a new label, rollback is a
  pointer to an older version's artifact. `register_model.py` wires it up with
  lineage in freeform tags (`dataset_md5`, `labels`, `seqeval_f1/…`). Custom
  metadata (`custom_metadata_list`) is broken in the SDK — use freeform tags.
- The registry and the runtime stay decoupled: the serving container pulls
  weights from Object Storage at startup (a pre-authenticated `MODEL_URI`), so
  promoting a model is a redeploy with a new URL, not an image rebuild.
- Known-broken in this tenancy: **classic `SINGLE_MODEL` deployment of an OCIR
  image never becomes ACTIVE.** 6/6 attempts reached "Instance pool is Running"
  and then failed ~5–8 minutes later. The only place with the real error is
  `DataScienceClient.list_work_request_errors(work_request_id)`
  (the generic `WorkRequestClient` 404s on the data-science work request):

  > 500 Errors occurred while bootstrapping the Model Deployment: There has been
  > error in downloading and unzipping model artifact.

  Ruled out experimentally: artifact bytes (downloads and unzips cleanly),
  upload vs. import-from-Object-Storage route, a 43-byte placeholder artifact,
  `MANAGED_NETWORKING_INTERNET_ACCESS`, custom networking with NAT + Service
  Gateway, artifact-less model. Audit events show only OCIR manifest reads at
  create time — no artifact fetch, no image layer pull; the deployment compute
  is invisible to the customer. Treat as a platform defect and open a support
  case instead of re-running permutations.
- Other deployment traps seen:

  | Configuration | Result |
  |---|---|
  | `SINGLE_MODEL_FLEX` + `INSTANCE_POOL` + OCIR | 400 MissingParameter |
  | Managed Compute Cluster (MCC) + OCIR | 404 at create |
  | Custom networking without IAM policy | "The specified subnet is not accessible" |
  | Any deployment without model artifact | 400 "Model Artifact not found" |

  Custom networking needs a policy like `Allow service datascience to use
  subnets / vnics / network-security-groups in tenancy` plus `read vcns /
  route-tables / security-lists`.

### Quotas (trial tenancy)

- Query the Limits API **before** designing around a shape; results are
  paginated (100/page — unpaginated listings silently hide entries).
- Trial values seen: `model-deploy-count = 1`; `standard-e4-core-count` and
  `-memory-count = 0`. Therefore **no user E4 VMs and no Container Instances**
  (the only Frankfurt CI shape is E4-based).
- Data Science **service-side quota** is separate: DS deployments and pipeline
  steps still get E4 machines even though your own E4 limit is 0.
- Usable user compute: `standard-e3` (16 AD cores), `standard-e2` (13),
  `standard-a1` (41 cores / 277 GB, ARM — Always Free size 4/24, needs arm64
  images).
- Only region `eu-frankfurt-1`; trial quotas cannot be raised.

### DevOps build and OCIR

- Git over HTTPS to a Code Repository uses user
  `<idcs-user>/Default/<email>` and an **auth token** as the password. Keep the
  token in an environment variable; never in the repository.
- Enable **project logging before the first build run**; service logs (SERVICE /
  `devops`) are essential for diagnosing build failures.
- The first build stage's predecessor is the build pipeline itself
  (`BuildPipelineStagePredecessor(id=<pipeline_id>)`).
- Runner `OL8_X86_64_STANDARD_10` ships **Podman**, not Docker — detect the
  engine in `build_spec.yaml`.
- Build pipeline parameters substitute as `${NAME}` in build-spec commands.
  Keep everything credential-like there: `OCIR_USERNAME`, `OCIR_TOKEN`. Nothing
  sensitive in git.
- Making the OCIR repository public allows anonymous pulls from VMs/CI — fine
  for a demo image, not for real workloads.
- Build steps push a **code-only** image; the model is fetched at container
  startup from Object Storage through a PAR (`MODEL_URI`), so the build itself
  needs no OCI SDK credentials and stays small and fast.

### Serving the model

- Any container host works as long as the image is in OCIR: a VM with Podman
  (used here), Container Instances (blocked by quota here), or Kubernetes.
- BYOC contract for DS deployments: HTTP service on a declared port with a
  health endpoint, `curl` present in the image, model artifact always required
  even if the image bakes the model in.
- This image: `GET /health`, `POST /predict {"text": ...}`, port 8080, model
  downloaded at startup into `/opt/model/ner-model` (`MODEL_DIR` override) from
  `MODEL_URI`.
- On a plain VM, **two firewall layers** must be opened or external traffic
  times out while `localhost` works: the Oracle Ubuntu iptables INPUT policy
  (only 22 allowed) and Podman's netavark FORWARD rules. Exact commands are in
  [`serving/README.md`](serving/README.md).

### Other OCI gotchas

- A route table cannot mix an Internet Gateway with the all-services Service
  Gateway target — use two route tables.
- VCN CIDR is not updatable (SDK 2.193) — plan the address space (/16) up front.
- Audit event delivery lags minutes; never conclude "nothing happened" from a
  fresh empty window.
- OCI API timestamps are UTC (Prague is UTC+1).
- `oci iam policy update` requires both `--statements` and `--version-date`.

## Checklist for a new end-to-end project

1. Pick auth: API key profile for scripts; session tokens only interactively.
2. IAM first: dynamic group for both resource-principal types, bucket policies,
   `log-content`; DevOps dynamic group for builds.
3. Store data in Object Storage; keep step code self-diagnosing (error logs to
   the bucket).
4. Build the pipeline with immutable artifacts in mind: upload while CREATING,
   rebuild the pipeline to change code.
5. Enable logging before debugging anything; read step logs by full path.
6. Model catalog: create the model, attach the artifact, only then deploy.
7. Decide serving early. Validate that DS Model Deployment works in your
   tenancy; if not, serve the OCIR image from a VM/CI/K8s.
8. Keep every secret in pipeline parameters or environment variables — never in
   git; use a PAR for run-time object access (`MODEL_URI`).
9. For VMs: open both firewall layers, `--restart=always`, small shape,
   teardown script.
10. Check Limits API (paginated) before choosing shapes; remember service quota
    differs from your quota.
11. Know the lifecycle: trial expiry stops paid resources; Always Free
    resources and Object Storage data survive.
12. Document each module in English with a source map and copy-paste
    self-tests.

## Costs and lifecycle

- Serving VM: `VM.Standard.E3.Flex` 1 OCPU / 8 GB, ~$0.05/h. Stop it with
  `python serving/teardown_serving.py --yes` (deletes VM, network, PARs).
- Trial: 30 days / $300. At expiry, paid resources stop (VM, OCIR, DevOps, DS);
  Always Free resources continue (A1 VM 4/24, 2x E2.1.Micro, 20 GB Object
  Storage). Data in bucket `ner-demo-data` survives; the OCIR image stops and
  must be rebuilt/re-pushed.

## Security rules

- Never commit `serving/api_config`, `serving/keys/`, PAR URLs or auth tokens —
  [`.gitignore`](.gitignore) excludes them in this repo.
- The model PAR is a time-limited credential: it lives in the local
  `serving/par_ids.json` and is passed as `MODEL_URI` at container run time,
  never in the repo.
- If a secret is ever committed or leaked: rotate it immediately (delete the
  old auth token, set the new one as the pipeline parameter) — removing the
  file is not enough, git history keeps it.

## Self-test

Evaluation metrics (expect F1 = 1.0 on 30 examples):

```python
import oci
cfg = oci.config.from_file("serving/api_config")
c = oci.object_storage.ObjectStorageClient(cfg)
print(c.get_object("frlhgky6byd1", "ner-demo-data",
                   "datasets/books-ner-dataset/evaluation/metrics.json").data.content.decode())
```

Live endpoint (polls `/health`, posts three sentences):

```bash
python serving/test_endpoint.py
```

Expected entities: `Alice`/`Bob` = PER, `Oracle`/`Google` = ORG,
`Frankfurt`/`London`/`Berlin` = LOC, `TensorFlow` = PRODUCT.

Registry idempotency (re-running an existing label reuses the model and skips
the artifact upload):

```bash
python register_model.py v1
```
