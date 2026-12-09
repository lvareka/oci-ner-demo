"""One-time setup: create the DevOps code repository for the build sources."""

import json
from pathlib import Path

import oci
from oci.devops.models import CreateRepositoryDetails

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "api_config"
IDS_FILE = HERE / "devops_ids.json"

PROJECT_ID = "ocid1.devopsproject.oc1.eu-frankfurt-1.amaaaaaanr5f4ciavbt3o2hph23p44n32tmasbviqgbxkw54ac4w4zh6lo5a"


def main():
    """Create the HOSTED code repository and persist its OCIDs to devops_ids.json."""
    cli = oci.devops.DevopsClient(oci.config.from_file(str(CONFIG)))
    proj_id = PROJECT_ID
    print("Using DevOps project:", proj_id, flush=True)

    print("Creating code repository ...", flush=True)
    repo = cli.create_repository(
        CreateRepositoryDetails(
            name="ner-serving-repo",
            project_id=proj_id,
            repository_type="HOSTED",
            description="Container build sources for NER serving",
        )
    ).data
    print("REPO_ID:", repo.id, repo.lifecycle_state, flush=True)
    print("HTTP_URL:", repo.http_url)
    print("SSH_URL:", repo.ssh_url)
    print("DEFAULT_BRANCH:", repo.default_branch)

    IDS_FILE.write_text(
        json.dumps(
            {
                "project_id": proj_id,
                "repo_id": repo.id,
                "http_url": repo.http_url,
                "ssh_url": repo.ssh_url,
                "default_branch": repo.default_branch,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except oci.exceptions.ServiceError as e:
        print("SERVICE_ERROR:", e.status, e.code, e.message)
        raise
