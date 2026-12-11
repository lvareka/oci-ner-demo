# NER Demo — Serving

FastAPI serving for the DistilBERT NER model trained by the pipeline in
[`../README.md`](../README.md). OCI DevOps builds a **code-only** image, pushes
it to OCIR, and a compute VM runs it with Podman. At startup the container
downloads the model from Object Storage through `MODEL_URI`.

This is the working alternative to managed Data Science Model Deployment, which
is blocked by a platform defect in this tenancy.

## Before running these scripts

A fresh clone intentionally contains no credentials. `api_config`, `keys/` and
`par_ids.json` are git-ignored, so OCI management scripts fail until you complete
the [root setup](../README.md#setup-from-a-fresh-clone). `test_endpoint.py` needs
no OCI authentication.

The checked-in `network_ids.json`, `vm_ids.json` and `devops_ids.json` refer to
the existing demo resources. Replace or regenerate them for another tenancy.

## Live endpoint

Base URL: <http://92.6.148.231:8080>

| Endpoint | Purpose |
|---|---|
| `GET /health` | Returns `{"status":"ok"}`. |
| `POST /predict` | Accepts `{"text":"..."}` and returns entities plus their count. |
| `GET /docs` | Swagger UI with a pre-filled prediction example. |

```bash
curl.exe -s -X POST http://92.6.148.231:8080/predict \
  -H "Content-Type: application/json" \
  -d "{\"text\":\"Alice deployed TensorFlow at Oracle in Frankfurt .\"}"
```

Expected entities: Alice/PER, TensorFlow/PRODUCT, Oracle/ORG and Frankfurt/LOC.
Input is split on whitespace, so punctuation should be separate tokens. The
model is trained on a small English synthetic dataset; other text can produce
noisy labels.

## Architecture and model lifecycle

```
Code:  build_repo/ → OCI DevOps → OCIR image → VM / Podman / FastAPI
Model: DS pipeline → Object Storage model tarball → Model Catalog artifact
                              │
                              └→ MODEL_URI (PAR) → container startup
```

The Model Catalog is the managed registry for artifacts, versions and lineage.
The VM deliberately uses a separate Object Storage copy through a PAR: the
container needs only an HTTPS URL, not OCI SDK credentials. Promotion or
rollback means recreating the container with another `MODEL_URI`; no image
rebuild is needed.

`entrypoint.sh` extracts the model into `MODEL_DIR` (default
`/opt/model/ner-model`). The service listens on port 8080 and follows the BYOC
serving contract, including a health endpoint and `curl` in the image.

## Source map

| Path | Purpose |
|---|---|
| `build_repo/` | Image source of truth: FastAPI app, entrypoint, Dockerfile and DevOps build spec. |
| `devops_setup.py` | Creates the OCI DevOps code repository. |
| `push_repo.py` | Pushes `build_repo/` over git HTTPS; requires `OCI_AUTH_TOKEN`. |
| `devops_build.py` | Creates the build stage if needed, starts a build and waits for completion. |
| `enable_devops_logging.py` | Enables DevOps service logging. |
| `make_ocir_public.py` | Allows anonymous pulls from the demo OCIR repository. |
| `test_endpoint.py` | Polls `/health` and posts three prediction samples; accepts an IP or base URL. |
| `teardown_serving.py` | Deletes the VM, network and PARs; requires `--yes`. |
| `network_ids.json`, `vm_ids.json`, `devops_ids.json` | Created resource identifiers. |
| `par_ids.json` | Local-only model PAR details used to construct `MODEL_URI`; git-ignored. |
| `api_config`, `keys/` | Local OCI and SSH credentials; sensitive and git-ignored. |

Local scripts authenticate with `oci.config.from_file('api_config')`.

## Current VM

- `VM.Standard.E3.Flex`, 1 OCPU / 8 GB, Ubuntu 24.04, public IP `92.6.148.231`.
- Podman runs `fra.ocir.io/frlhgky6byd1/ner-serving:v7` with
  `--restart=always` and port `8080:8080`.
- The public OCIR repository permits anonymous image pulls.

Two host firewall rules are required in addition to the VCN security rules:

```bash
sudo iptables -I INPUT 5 -p tcp -m state --state NEW --dport 8080 -j ACCEPT
sudo iptables -I FORWARD 1 -p tcp -d 10.88.0.0/16 --dport 8080 \
  -m state --state NEW,RELATED,ESTABLISHED -j ACCEPT
sudo netfilter-persistent save
```

Without both INPUT and Podman/netavark FORWARD access, localhost can work while
external requests time out.

## Rebuild and redeploy

### Rebuild after code changes

1. Edit `build_repo/` and bump `IMAGE_TAG` in `build_repo/build_spec.yaml`
   (current tag: `v7`).
2. Push and build:

   ```bash
   OCI_AUTH_TOKEN=<auth-token> python push_repo.py
   python devops_build.py
   ```

3. Recreate the container on the VM:

   ```bash
   ssh -i keys/vm_key ubuntu@92.6.148.231
   sudo podman pull fra.ocir.io/frlhgky6byd1/ner-serving:v7
   sudo podman rm -f ner-serving
   sudo podman run -d --name ner-serving --restart=always -p 8080:8080 \
     -e MODEL_URI=<model-PAR-URL> \
     fra.ocir.io/frlhgky6byd1/ner-serving:v7
   ```

4. Verify with `python test_endpoint.py`.

### Deploy another model version

Register the trained model and create or select a PAR for its Object Storage
object, then recreate the container with the new `MODEL_URI`. Rollback uses the
URI of an earlier model object.

Create a replacement PAR when needed:

```bash
oci os preauth-request create --config-file api_config \
  --name ner-model-par-serving --bucket-name ner-demo-data \
  --namespace frlhgky6byd1 --access-type ObjectRead \
  --object-name datasets/books-ner-dataset/model/ner-model.tar.gz \
  --time-expires 2026-12-31
```

The build uses pipeline parameters `OCIR_USERNAME` and `OCIR_TOKEN`. The model
PAR is supplied only at container run time.

## Model Catalog

`../register_model.py` creates or finds the `ner-model` version set, registers a
version label, attaches lineage tags and uploads the model artifact from Object
Storage. Re-running an existing label reuses the model and skips an existing
artifact.

The catalog provides the managed audit trail and the artifact required by
managed Model Deployment. The Object Storage PAR is the runtime delivery
mechanism for this VM; it is not a catalog limitation.

## Managed Model Deployment status

Classic `SINGLE_MODEL` BYOC deployments fail to become ACTIVE in this tenancy.
The service reports:

```text
500 Errors occurred while bootstrapping the Model Deployment:
There has been error in downloading and unzipping model artifact.
```

Use `DataScienceClient.list_work_request_errors(work_request_id)` to read the
detailed error. Artifact and networking variations failed identically, so this
is treated as a platform defect rather than a demo configuration issue. No
further deployment permutations are needed unless Oracle reports a fix.

## Cost, cleanup and security

- The VM costs approximately $0.05/h from trial credits.
- Run `python teardown_serving.py --yes` to delete the VM, network and model
  PARs. This operation is destructive.
- Never commit `api_config`, `keys/`, `par_ids.json`, PAR URLs or auth tokens.
- Use the current auth token as `OCI_AUTH_TOKEN` for git pushes and rotate any
  leaked credential immediately.
- The public image and unauthenticated HTTP endpoint are suitable for this demo,
  not for sensitive production workloads.
