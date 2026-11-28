"""
Copia servidor/lanzar.sh a datamull-web usando "Ejecutar comando" de Oracle
(no necesita SSH) y muestra la salida. No toca el token guardado en el servidor.
"""
import sys
import time
from pathlib import Path

import oci

INSTANCIA = "ocid1.instance.oc1.ca-montreal-1.an4xkljread4pjic7jkr4mczqhhnk5veteu7ky33upikl2jhl5wu7pekwntq"
LANZAR = (Path(__file__).parent / "lanzar.sh").read_text()

SCRIPT = f"""#!/bin/bash
D=/var/lib/ocarun/fliip
cat > $D/lanzar.sh.nuevo <<'FIN_LANZAR'
{LANZAR}FIN_LANZAR
bash -n $D/lanzar.sh.nuevo && mv $D/lanzar.sh.nuevo $D/lanzar.sh && chmod 700 $D/lanzar.sh
echo "== lanzar.sh actualizado =="; grep -n 'W=' $D/lanzar.sh | head -4
echo "== crontab =="; crontab -l
echo "== registro =="; tail -n 5 $D/registro.log
"""
assert len(SCRIPT.encode()) < 4000, "el script supera 4 KB"

m = oci.compute_instance_agent.models
config = oci.config.from_file()
cliente = oci.compute_instance_agent.ComputeInstanceAgentClient(config)
cmd = cliente.create_instance_agent_command(m.CreateInstanceAgentCommandDetails(
    compartment_id=config["tenancy"],
    display_name="actualizar-disparador-fliip",
    execution_time_out_in_seconds=300,
    target=m.InstanceAgentCommandTarget(instance_id=INSTANCIA),
    content=m.InstanceAgentCommandContent(
        source=m.InstanceAgentCommandSourceViaTextDetails(source_type="TEXT", text=SCRIPT),
        output=m.InstanceAgentCommandOutputViaTextDetails(output_type="TEXT")),
)).data
print("Comando creado:", cmd.id, flush=True)

for _ in range(90):  # hasta ~15 min
    time.sleep(10)
    try:
        ex = cliente.get_instance_agent_command_execution(cmd.id, INSTANCIA).data
    except oci.exceptions.ServiceError as e:
        print("esperando…", e.status, flush=True)
        continue
    print("estado:", ex.delivery_state, ex.lifecycle_state, flush=True)
    if ex.lifecycle_state in ("SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELED"):
        c = ex.content
        print("código de salida:", getattr(c, "exit_code", None))
        print(getattr(c, "text", "") or "")
        sys.exit(0 if ex.lifecycle_state == "SUCCEEDED" else 1)
print("El servidor no recogió el comando a tiempo.")
sys.exit(1)
