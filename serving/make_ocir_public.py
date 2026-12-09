"""Make the OCIR container repository public (anonymous pull for the VM)."""

from pathlib import Path

import oci
from oci.artifacts.models import UpdateContainerRepositoryDetails

CONFIG = Path(__file__).resolve().parent / "api_config"
REPO_NAME = "ner-serving"


def main():
    """Make the container repository public so the VM can pull anonymously."""
    cfg = oci.config.from_file(str(CONFIG))
    cli = oci.artifacts.ArtifactsClient(cfg)

    repo = cli.get_container_repository(
        repository_name=REPO_NAME, compartment_id=cfg["tenancy"]
    ).data
    print("repo:", repo.id, repo.display_name, "public:", repo.is_public)
    updated = cli.update_container_repository(
        repository_id=repo.id,
        update_container_repository_details=UpdateContainerRepositoryDetails(is_public=True),
    ).data
    print("UPDATED public:", updated.is_public)


if __name__ == "__main__":
    main()
