"""Trigger the DevOps build pipeline (build_repo/ -> container image in OCIR).

Creates the build stage on first use, then starts a build run and waits for a
terminal state. Resource OCIDs are read from devops_ids.json.

Usage: python devops_build.py
"""

import json
import time
from pathlib import Path

import oci
from oci.devops.models import (
    BuildPipelineStagePredecessor,
    BuildPipelineStagePredecessorCollection,
    BuildSourceCollection,
    CreateBuildRunDetails,
    CreateBuildStageDetails,
    DevopsCodeRepositoryBuildSource,
)

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "api_config"
IDS_FILE = HERE / "devops_ids.json"

REPO_NAME = "ner-serving-repo"
BUILD_IMAGE = "OL8_X86_64_STANDARD_10"


def main():
    """Ensure pipeline + stage exist, run one build, wait for the final state."""
    cfg = oci.config.from_file(str(CONFIG))
    cli = oci.devops.DevopsClient(cfg)
    ids = json.loads(IDS_FILE.read_text())
    bp_id = ids["build_pipeline_id"]

    print("Using build pipeline:", bp_id, flush=True)
    # Stages can only be created once the pipeline itself is ACTIVE.
    while True:
        st = cli.get_build_pipeline(bp_id).data.lifecycle_state
        print("pipeline state:", st, flush=True)
        if st == "ACTIVE":
            break
        if st in {"FAILED", "DELETED"}:
            raise RuntimeError(f"pipeline in bad state: {st}")
        time.sleep(10)

    # Reuse an existing stage; build_spec.yaml is read from git at run time.
    existing = cli.list_build_pipeline_stages(build_pipeline_id=bp_id).data.items
    if existing:
        stage = existing[0]
        print("Reusing existing stage:", stage.id, stage.lifecycle_state, flush=True)
    else:
        print("Creating build stage ...", flush=True)
        stage = cli.create_build_pipeline_stage(
            CreateBuildStageDetails(
                display_name="build-and-push",
                build_pipeline_stage_type="BUILD",
                build_pipeline_id=bp_id,
                # The first stage's predecessor is the pipeline itself (OCI rule).
                build_pipeline_stage_predecessor_collection=BuildPipelineStagePredecessorCollection(
                    items=[BuildPipelineStagePredecessor(id=bp_id)]
                ),
                build_spec_file="build_spec.yaml",
                image=BUILD_IMAGE,
                stage_execution_timeout_in_seconds=3600,
                primary_build_source=REPO_NAME,
                build_source_collection=BuildSourceCollection(
                    items=[
                        DevopsCodeRepositoryBuildSource(
                            name=REPO_NAME,
                            branch="main",
                            repository_url=ids["http_url"],
                            repository_id=ids["repo_id"],
                        )
                    ]
                ),
            )
        ).data
        ids["build_stage_id"] = stage.id
        IDS_FILE.write_text(json.dumps(ids, indent=2))
    print("BUILD_STAGE_ID:", stage.id, stage.lifecycle_state, flush=True)

    print("Starting build run ...", flush=True)
    br = cli.create_build_run(
        CreateBuildRunDetails(
            display_name="ner-serving-build", build_pipeline_id=bp_id
        )
    ).data
    print("BUILD_RUN_ID:", br.id, flush=True)

    # Build logs go to OCI Logging (devops SERVICE log), not to this stdout.
    terminal = {"SUCCEEDED", "FAILED", "CANCELED"}
    while True:
        r = cli.get_build_run(br.id).data
        print(
            f"[{time.strftime('%H:%M:%S')}] build_run={r.lifecycle_state} "
            f"progress={getattr(r, 'build_run_progress', None)}",
            flush=True,
        )
        if r.lifecycle_state in terminal:
            print(
                "FINAL_BUILD_STATE:",
                r.lifecycle_state,
                getattr(r, "lifecycle_details", ""),
            )
            break
        time.sleep(30)


if __name__ == "__main__":
    try:
        main()
    except oci.exceptions.ServiceError as e:
        print("SERVICE_ERROR:", e.status, e.code, e.message)
        raise
