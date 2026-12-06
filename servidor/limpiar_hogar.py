"""Borra de datamull-web los archivos que dejó el intento de instalar Hogar
(/var/lib/ocarun/hogar). Usa «Ejecutar comando» de Oracle, sin SSH."""
import sys
import time

import oci

NOMBRE = "datamull-web"
SCRIPT = "#!/bin/bash\nrm -rf /var/lib/ocarun/hogar && echo borrado; ls /var/lib/ocarun\n"

config = oci.config.from_file()
compute = oci.core.ComputeClient(config)
agente = oci.compute_instance_agent.ComputeInstanceAgentClient(config)
m = oci.compute_instance_agent.models
ident = oci.identity.IdentityClient(config)
comps = [config["tenancy"]] + [c.id for c in oci.pagination.list_call_get_all_results(
    ident.list_compartments, config["tenancy"], compartment_id_in_subtree=True).data]
inst = next(i for c in comps for i in oci.pagination.list_call_get_all_results(compute.list_instances, c).data
            if i.display_name == NOMBRE and i.lifecycle_state == "RUNNING")
cmd = agente.create_instance_agent_command(m.CreateInstanceAgentCommandDetails(
    compartment_id=inst.compartment_id, display_name="limpiar-hogar", execution_time_out_in_seconds=300,
    target=m.InstanceAgentCommandTarget(instance_id=inst.id),
    content=m.InstanceAgentCommandContent(
        source=m.InstanceAgentCommandSourceViaTextDetails(source_type="TEXT", text=SCRIPT),
        output=m.InstanceAgentCommandOutputViaTextDetails(output_type="TEXT")))).data
for _ in range(120):
    time.sleep(5)
    try:
        ex = agente.get_instance_agent_command_execution(cmd.id, inst.id).data
    except oci.exceptions.ServiceError:
        continue
    if ex.lifecycle_state in ("SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELED"):
        print(getattr(ex.content, "text", ""))
        sys.exit(0 if ex.lifecycle_state == "SUCCEEDED" else 1)
sys.exit("El servidor no recogió el comando a tiempo.")
