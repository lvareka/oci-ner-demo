"""Rebuild the NER demo pipeline (prepare-data -> train -> evaluate).

Pipeline step artifacts are immutable once a pipeline is ACTIVE, so changing
step code (ner_step.py / ner-artifact.zip) requires creating a new pipeline.
Writes pipeline_ids.json, which run_pipeline.py reads by default.

Usage: python rebuild_pipeline.py
"""

import datetime
import io
import json
import time
from pathlib import Path

import oci
from oci.data_science.models import (
    CreatePipelineDetails,
    PipelineCustomScriptStepDetails,
    PipelineLogConfigurationDetails,
    PipelineInfrastructureConfigurationDetails,
    PipelineShapeConfigDetails,
    PipelineStepConfigurationDetails,
)

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "serving" / "api_config"
ARTIFACT = HERE / "ner-artifact.zip"
PIPELINE_IDS = HERE / "pipeline_ids.json"

PROJECT = "ocid1.datascienceproject.oc1.eu-frankfurt-1.amaaaaaanr5f4cia2cwcd4khj25wxyab66ihzy7eass5t6ea4wcrnworaywa"
LOG_GROUP = "ocid1.loggroup.oc1.eu-frankfurt-1.amaaaaaanr5f4ciawpz2yibod4yqjforwt52whshko4nr3lsntk3gsjndqda"

# Contract shared with ner_step.py: storage location + entrypoint file name.
ENV_COMMON = {
    "OCI_BUCKET": "ner-demo-data",
    "OCI_NAMESPACE": "frlhgky6byd1",
    "OCI_PREFIX": "datasets/books-ner-dataset",
    "PIPELINE_STEP_RUN_ENTRYPOINT": "ner_step.py",
}


def infra():
    """Per-step compute. E4 is used because this trial has zero user E4 quota
    but the service itself provisions E4 for pipeline steps."""
    return PipelineInfrastructureConfigurationDetails(
        shape_name="VM.Standard.E4.Flex",
        block_storage_size_in_gbs=50,
        shape_config_details=PipelineShapeConfigDetails(
            ocpus=2.0, memory_in_gbs=16.0
        ),
    )


def step(name, action, depends_on, max_runtime):
    """Build one CUSTOM_SCRIPT step; NER_ACTION selects the function at runtime."""
    env = dict(ENV_COMMON)
    env["NER_ACTION"] = action
    return PipelineCustomScriptStepDetails(
        step_name=name,
        step_type="CUSTOM_SCRIPT",
        depends_on=depends_on,
        step_configuration_details=PipelineStepConfigurationDetails(
            environment_variables=env,
            maximum_runtime_in_minutes=max_runtime,
        ),
        step_infrastructure_configuration_details=infra(),
    )


def wait_for_state(client, pipeline_id, target, timeout_s=600):
    """Poll until the pipeline reaches target; fail fast on bad states."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        p = client.get_pipeline(pipeline_id).data
        print(f"  pipeline state: {p.lifecycle_state}", flush=True)
        if p.lifecycle_state == target:
            return p
        if p.lifecycle_state in ("FAILED", "DELETED", "DELETING"):
            raise RuntimeError(f"Pipeline entered {p.lifecycle_state}")
        time.sleep(10)
    raise TimeoutError(f"Pipeline did not reach {target} within {timeout_s}s")


def main():
    cfg = oci.config.from_file(str(CONFIG))
    client = oci.data_science.DataScienceClient(cfg)
    tag = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")

    details = CreatePipelineDetails(
        compartment_id=cfg["tenancy"],
        project_id=PROJECT,
        display_name=f"ner-demo-pipeline-{tag}",
        description="NER demo pipeline: prepare-data -> train -> evaluate (templated dataset, 15 epochs)",
        step_details=[
            step("prepare-data", "prepare", None, 90),
            step("train", "train", ["prepare-data"], 180),
            step("evaluate", "evaluate", ["train"], 90),
        ],
        log_configuration_details=PipelineLogConfigurationDetails(
            enable_logging=True,
            enable_auto_log_creation=True,
            log_group_id=LOG_GROUP,
        ),
    )

    resp = client.create_pipeline(details)
    pid = resp.data.id
    print(f"Created pipeline {resp.data.display_name}: {pid}")
    print(f"Initial state: {resp.data.lifecycle_state}")

    # The same zip is uploaded to every step; NER_ACTION differentiates them.
    data = ARTIFACT.read_bytes()
    for name in ("prepare-data", "train", "evaluate"):
        client.create_step_artifact(
            pid,
            name,
            io.BytesIO(data),
            content_disposition='attachment; filename="artifact.zip"',
        )
        print(f"Uploaded artifact to step: {name}")

    p = wait_for_state(client, pid, "ACTIVE")
    print(f"Pipeline is {p.lifecycle_state}")

    PIPELINE_IDS.write_text(
        json.dumps(
            {"pipeline_id": pid, "display_name": resp.data.display_name}, indent=2
        )
    )
    print(f"Pipeline ID written to {PIPELINE_IDS.name}")


if __name__ == "__main__":
    main()
