"""Create a pipeline run and monitor it to completion.

Usage:
  python run_pipeline.py                    # pipeline from pipeline_ids.json
  python run_pipeline.py <pipeline-ocid>    # explicit pipeline
  python run_pipeline.py --run <run-ocid>   # monitor an existing run

Exit code 0 on SUCCEEDED, 1 otherwise.
"""

import datetime
import json
import sys
import time
from pathlib import Path

import oci
from oci.data_science.models import CreatePipelineRunDetails

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "serving" / "api_config"
PIPELINE_IDS = HERE / "pipeline_ids.json"

TERMINAL = {"SUCCEEDED", "FAILED", "CANCELED", "DELETED", "NEEDS_ATTENTION"}


def monitor(client, run_id):
    """Print step states every 30 s; return True only if the run succeeded."""
    while True:
        r = client.get_pipeline_run(run_id).data
        steps = {s.step_name: s.lifecycle_state for s in r.step_runs}
        print(
            f"[{time.strftime('%H:%M:%S')}] run={r.lifecycle_state} steps={steps}",
            flush=True,
        )
        if r.lifecycle_state in TERMINAL:
            print(f"FINAL: {r.lifecycle_state} ({r.lifecycle_details})")
            for s in r.step_runs:
                print(
                    f"  step {s.step_name}: {s.lifecycle_state} "
                    f"({s.lifecycle_details}) started={s.time_started} "
                    f"finished={s.time_finished}"
                )
            return r.lifecycle_state == "SUCCEEDED"
        time.sleep(30)


def main():
    cfg = oci.config.from_file(str(CONFIG))
    client = oci.data_science.DataScienceClient(cfg)

    args = sys.argv[1:]
    if args and args[0] == "--run":
        if len(args) < 2:
            sys.exit("Usage: python run_pipeline.py --run <run-ocid>")
        run_id = args[1]
        print(f"Monitoring existing run: {run_id}")
    else:
        pipeline_id = (
            args[0]
            if args
            else json.loads(PIPELINE_IDS.read_text())["pipeline_id"]
        )
        tag = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
        run = client.create_pipeline_run(
            CreatePipelineRunDetails(
                compartment_id=cfg["tenancy"],
                pipeline_id=pipeline_id,
                display_name=f"ner-demo-run-{tag}",
            )
        ).data
        run_id = run.id
        print(f"Created pipeline run: {run_id} ({run.lifecycle_state})")

    sys.exit(0 if monitor(client, run_id) else 1)


if __name__ == "__main__":
    main()
