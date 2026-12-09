"""One-time setup: enable DevOps service logs for the build pipeline project."""

from pathlib import Path

import oci
from oci.logging.models import (
    Configuration,
    CreateLogDetails,
    OciService,
)

CONFIG = Path(__file__).resolve().parent / "api_config"

PROJECT = "ocid1.devopsproject.oc1.eu-frankfurt-1.amaaaaaanr5f4ciavbt3o2hph23p44n32tmasbviqgbxkw54ac4w4zh6lo5a"
LOG_GROUP_ID = "ocid1.loggroup.oc1.eu-frankfurt-1.amaaaaaanr5f4ciawpz2yibod4yqjforwt52whshko4nr3lsntk3gsjndqda"


def main():
    """Create the DevOps SERVICE log once; exits early if it already exists."""
    cfg = oci.config.from_file(str(CONFIG))
    cli = oci.logging.LoggingManagementClient(cfg)

    lg = cli.get_log_group(LOG_GROUP_ID).data
    print("log group:", lg.display_name, lg.lifecycle_state)

    existing = cli.list_logs(LOG_GROUP_ID).data
    for l in existing:
        src = getattr(l.configuration.source, "resource", None) if l.configuration else None
        print(" existing log:", l.display_name, l.log_type, src)
        if l.log_type == "SERVICE" and src == PROJECT:
            print("ALREADY_PRESENT", l.id)
            return

    log = cli.create_log(
        LOG_GROUP_ID,
        CreateLogDetails(
            display_name="ner-devops-log",
            log_type="SERVICE",
            is_enabled=True,
            retention_duration=30,
            configuration=Configuration(
                compartment_id=cfg["tenancy"],
                source=OciService(
                    source_type="OCISERVICE",
                    service="devops",
                    resource=PROJECT,
                    category="all",
                ),
            ),
        ),
    ).data
    print("CREATED_LOG:", log.id, log.lifecycle_state)


if __name__ == "__main__":
    try:
        main()
    except oci.exceptions.ServiceError as e:
        print("SERVICE_ERROR:", e.status, e.code, e.message)
        raise
