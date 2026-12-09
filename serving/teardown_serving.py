"""Terminate the serving VM and delete its network, security lists and PARs.

Uses explicit OCIDs from vm_ids.json and network_ids.json. DESTRUCTIVE: this
removes the live demo endpoint.

Usage: python teardown_serving.py --yes
"""

import json
import sys
import time
from pathlib import Path

import oci

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "api_config"
NAMESPACE = "frlhgky6byd1"
BUCKET = "ner-demo-data"


def terminate(compute, instance_id):
    """Terminate the instance and wait until it is gone (404 counts as gone)."""
    print("Terminating instance", instance_id)
    compute.terminate_instance(instance_id, preserve_boot_volume=False)
    while True:
        try:
            st = compute.get_instance(instance_id).data.lifecycle_state
        except oci.exceptions.ServiceError as e:
            if e.status == 404:
                return
            raise
        print("  instance:", st)
        if st == "TERMINATED":
            return
        time.sleep(10)


def main():
    if "--yes" not in sys.argv:
        sys.exit("Destructive operation: re-run with --yes to terminate the serving VM.")

    cfg = oci.config.from_file(str(CONFIG))
    compute = oci.core.ComputeClient(cfg)
    vnet = oci.core.VirtualNetworkClient(cfg)
    storage = oci.object_storage.ObjectStorageClient(cfg)

    vm_ids = json.loads((HERE / "vm_ids.json").read_text())
    net = json.loads((HERE / "network_ids.json").read_text())

    terminate(compute, vm_ids["instance"])

    # Delete dependents first: subnets -> route tables/security lists -> gateways -> VCN.
    for key in ("sub_pub", "sub_priv"):
        vnet.delete_subnet(net[key])
        print("Deleted subnet", key)
    for key in ("rt_pub", "rt_priv"):
        vnet.delete_route_table(net[key])
    for key in ("sl_pub", "sl_priv"):
        vnet.delete_security_list(net[key])
    vnet.delete_internet_gateway(net["igw"])
    vnet.delete_nat_gateway(net["nat"])
    vnet.delete_service_gateway(net["sgw"])
    vnet.delete_vcn(net["vcn"])
    print("Deleted VCN", net["vcn"])

    for par in storage.list_preauthenticated_requests(NAMESPACE, BUCKET).data:
        if par.name.startswith("ner-model-par-"):
            storage.delete_preauthenticated_request(NAMESPACE, BUCKET, par.id)
            print("Deleted PAR", par.name)

    print("Teardown complete.")


if __name__ == "__main__":
    main()
