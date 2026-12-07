# NER Demo — Serving

FastAPI container for the DistilBERT NER model trained by the OCI Data Science
pipeline in `../` (see [`../README.md`](../README.md)). The image is built by OCI
DevOps, stored in OCIR, and runs on a plain compute VM under Podman — the
working alternative to the Data Science BYOC deployment, which is blocked by a
platform bug in this tenancy (see below).

## Live endpoint (2026-12-07)

```
http://92.6.148.231:8080
  GET  /health   -> {"status":"ok"}
  POST /predict  -> {"text":"...","entities":[{"text":"Alice","label":"PER"},...],"count":N}
  GET  /docs     -> Swagger UI (interactive Try-it-out)
```

Sample:

```bash
curl.exe -s -X POST http://92.6.148.231:8080/predict \
  -H "Content-Type: application/json" \
  -d "{\"text\":\"Alice Novak works at Oracle in Frankfurt .\"}"
# {"text":"Alice Novak works at Oracle in Frankfurt .","entities":[
#   {"text":"Alice","label":"PER"},{"text":"Novak","label":"PER"},
#   {"text":"Oracle","label":"ORG"},{"text":"Frankfurt","label":"LOC"}],"count":4}
```

Labels: `PER`, `ORG`, `LOC`, `PRODUCT`. Input is split on whitespace; write
punctuation as separate words. Czech text gives noisy tags (model trained on an
English templated dataset) — expected.

## Architecture

```
OCI Data Science Pipeline         OCI DevOps Build              OCIR (public repo)
 prepare-data -> train -> eval     podman build + push    =>    fra.ocir.io/frlhgky6byd1/ner-serving:v3
        |                                                              |
        v                                                              v
   Model artifact (tarball in Object Storage)              Compute VM (VM.Standard.E3.Flex, Ubuntu 24.04)
   bucket ner-demo-data                                    Podman container, --restart=always, :8080
                                                           public IP 92.6.148.231
```

The model is baked into the image at `/opt/model/ner-model` (override with
`MODEL_DIR`). The build downloads it via a pre-authenticated request (PAR). The
PAR URL is a build pipeline parameter (`MODEL_PAR_URL`), not part of the
repository; the current one expires 2026-12-14.

## Where the source code is

| Path | What it is |
|---|---|
| `build_repo/` | **Source of truth for the image**: `app.py` (FastAPI), `Dockerfile`, `build_spec.yaml` (DevOps build: download model, `podman build`, push to OCIR). |
| `devops_setup.py` | One-time: creates the OCI DevOps code repository. |
| `push_repo.py` | Pushes `build_repo/` to the code repo over git HTTPS. Needs `OCI_AUTH_TOKEN` (Customer secret key auth token) in the environment. |
| `devops_build.py` | Creates the build stage on first use, triggers a build run, waits for it. OCIDs from `devops_ids.json`. |
| `enable_devops_logging.py` | One-time: enables the DevOps service log in the log group. |
| `make_ocir_public.py` | One-time: makes the OCIR repo public so the VM pulls anonymously. |
| `test_endpoint.py` | Smoke test: polls `/health`, POSTs three samples. Defaults to the public IP in `vm_ids.json`; accepts an IP or base URL argument. |
| `teardown_serving.py` | Destructive: terminates the VM and deletes the network + PARs (OCIDs from `*.json`). Requires `--yes`. |
| `network_ids.json`, `vm_ids.json`, `devops_ids.json` | Created resource OCIDs. |
| `par_ids.json` | Local only (contains the model PAR credential URL) — git-ignored. |
| `api_config`, `keys/oci_api_key.pem`, `keys/vm_key` | OCI API-key auth profile and SSH key for `ubuntu@<public-ip>`. **Sensitive — never commit.** |
| `../gen_data.py`, `../ner_step.py`, `../ner-artifact.zip`, `../rebuild_pipeline.py`, `../run_pipeline.py` | Pipeline module (see `../README.md`). |

All scripts authenticate with the API-key profile
`oci.config.from_file('api_config')`; session tokens used during setup expire
after ~1 h and are no longer needed.

## VM layout (current serving host)

- Shape `VM.Standard.E3.Flex` 1 OCPU / 8 GB, Ubuntu 24.04, AD-1, public subnet
  `10.0.1.0/24` of VCN `ner-serving-vcn` (`network_ids.json`).
- Cloud-init: `apt-get install -y podman` then
  `podman run -d --name ner-serving --restart=always -p 8080:8080 fra.ocir.io/frlhgky6byd1/ner-serving:v3`
  (anonymous pull — OCIR repo is public).
- **Two firewall layers had to be opened** (otherwise external SYN times out
  while `localhost:8080` and the private IP work):
  1. Host iptables — Oracle Ubuntu image rejects INPUT except 22:
     `sudo iptables -I INPUT 5 -p tcp -m state --state NEW --dport 8080 -j ACCEPT`
  2. Podman/netavark adds only outbound FORWARD rules; inbound to containers is
     rejected:
     `sudo iptables -I FORWARD 1 -p tcp -d 10.88.0.0/16 --dport 8080 -m state --state NEW,RELATED,ESTABLISHED -j ACCEPT`
  Both persisted with `sudo netfilter-persistent save`.
- VCN: public route table (IGW) for the VM subnet; private route table
  (NAT + Service Gateway "All FRA Services") for `10.0.2.0/24`, left over from
  the Data Science custom-networking experiment. One route table cannot mix IGW
  and all-services SGW targets.

## Rebuild / redeploy the image

1. Edit `build_repo/` sources. `IMAGE_TAG` is already bumped to `v4` (the live
   VM still runs `v3`, built before the cleanup; behavior is identical).
2. Push the sources:

   ```bash
   OCI_AUTH_TOKEN=<auth-token> python push_repo.py
   ```

3. Trigger the build: `python devops_build.py`. Steps: download model via PAR
   -> `podman build` -> login/push to OCIR.
4. On the VM (`ssh -i keys/vm_key ubuntu@92.6.148.231`):

   ```bash
   sudo podman pull fra.ocir.io/frlhgky6byd1/ner-serving:v4
   sudo podman rm -f ner-serving
   sudo podman run -d --name ner-serving --restart=always -p 8080:8080 \
     fra.ocir.io/frlhgky6byd1/ner-serving:v4
   ```

5. Verify: `python test_endpoint.py`.

If the PAR has expired, create a new one and update the `MODEL_PAR_URL` build
pipeline parameter (console: DevOps -> build pipeline -> Parameters; no
repository change is needed):

```bash
oci os preauth-request create --config-file api_config \
  --name ner-model-par-build --bucket-name ner-demo-data \
  --namespace frlhgky6byd1 --access-type ObjectRead \
  --object-name datasets/books-ner-dataset/model/ner-model.tar.gz \
  --time-expires 2026-12-31
```

Build pipeline parameters: `OCIR_USERNAME`, `OCIR_TOKEN` (rotated 2026-12-07;
the old token was deleted) and `MODEL_PAR_URL`.

## DS Model Deployment — blocked by platform bug (trial tenancy)

The intended managed route (classic `SINGLE_MODEL` instance-pool deployment of
the OCIR image) **cannot become ACTIVE** in this tenancy. 5/5 deployments
failed; the real error is only visible via
`DataScienceClient.list_work_request_errors(work_request_id)`:

> 500 Errors occurred while bootstrapping the Model Deployment: There has been
> error in downloading and unzipping model artifact.

Ruled out experimentally: artifact bytes (stored ZIP downloads via
`get_model_artifact_content` and unzips cleanly), artifact route
(import-from-Object-Storage vs. direct upload), artifact size (43-byte
placeholder fails the same), egress (`MANAGED_NETWORKING_INTERNET_ACCESS`),
custom networking with NAT + Service Gateway, artifact-less model (rejected:
"Model Artifact not found" — an artifact is mandatory). Audit shows only OCIR
manifest reads at create time; no artifact fetch or layer pull ever happens —
the failure is service-internal. Treat as a platform defect; Oracle support
case territory. Do not re-run permutations before a fix is suspected.

Other DS traps seen: MCC + OCIR -> 404 at create; `SINGLE_MODEL_FLEX` +
INSTANCE_POOL + OCIR -> 400 MissingParameter; custom networking needs IAM policy
`ModelDeployCustomNetPolicy` (`Allow service datascience to use subnets / vnics /
network-security-groups in tenancy` + `read vcns / route-tables /
security-lists`).

## Trial quotas (Limits API, 2026-12-07)

- `model-deploy-count` = 1 concurrent DS deployment.
- `standard-e4-core-count` / `-memory-count` = **0** — E4-based products
  (Container Instances `CI.Standard.E4.Flex`, user E4 VMs) are impossible.
  DS deployments and pipeline steps use service-side quota, which is why their
  E4 instances exist.
- Usable: `standard-e3` (16 AD cores), `standard-e2` (13), `standard-a1`
  (41 cores / 277 GB — Always Free size 4/24, ARM; needs arm64 image build).
- Only region: `eu-frankfurt-1`.

## Costs and lifecycle

- VM E3 1 OCPU/8 GB ~ $0.05/h (trial credits). Cleanup:
  `python teardown_serving.py --yes` (terminates the VM, deletes subnets, route
  tables, security lists, gateways, VCN and the model PARs).
- After the 30-day trial expires, all paid resources stop (VM, OCIR, DevOps,
  DS); Always Free resources (A1 VM, Object Storage 20 GB) continue. The model
  tarball and the dataset live in bucket `ner-demo-data` (`frlhgky6byd1`).
- Local 245 MB model copies were removed during the cleanup; the bucket holds
  both `model/ner-model.tar.gz` and `serving/ner-serving-artifact.zip`.

## Security

- Never commit `api_config`, `keys/*`, or auth tokens. A token leaked in a
  traceback on 2026-12-07 was rotated: the old token was deleted, the
  replacement exists only as the build pipeline `OCIR_TOKEN` default, and local
  copies were removed.
- The model PAR is a time-limited credential kept only in the build pipeline
  parameter `MODEL_PAR_URL` and the local, git-ignored `par_ids.json` — never in
  the repository. It expires 2026-12-14; rotate it then.
- New git pushes need the rotated auth token (`OCI_AUTH_TOKEN`).
