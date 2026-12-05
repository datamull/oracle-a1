"""
Instala o actualiza la API de Hogar en el servidor de Oracle SIN SSH,
usando «Ejecutar comando» del agente de la instancia (igual que oracle-a1).

1. Abre los puertos 80 y 443 en la lista de seguridad de la subred (si faltan).
2. Envía api.py e instalar.sh en trozos (cada comando admite ~4 KB).
3. Ejecuta instalar.sh con sudo y muestra el resultado (incluida la URL).

Variables: INSTANCIA = nombre visible de la instancia (por defecto datamull-web).
"""
import base64
import io
import os
import sys
import tarfile
import time
from pathlib import Path

import oci

NOMBRE = os.environ.get("INSTANCIA", "datamull-web")
AQUI = Path(__file__).parent
DIR = "/var/lib/ocarun/hogar"

config = oci.config.from_file()
tenancy = config["tenancy"]
compute = oci.core.ComputeClient(config)
red = oci.core.VirtualNetworkClient(config)
agente = oci.compute_instance_agent.ComputeInstanceAgentClient(config)
m = oci.compute_instance_agent.models


def compartimentos():
    ids = [tenancy]
    ident = oci.identity.IdentityClient(config)
    for c in oci.pagination.list_call_get_all_results(
            ident.list_compartments, tenancy, compartment_id_in_subtree=True).data:
        if c.lifecycle_state == "ACTIVE":
            ids.append(c.id)
    return ids


def buscar_instancia():
    for comp in compartimentos():
        for i in oci.pagination.list_call_get_all_results(compute.list_instances, comp).data:
            if i.display_name == NOMBRE and i.lifecycle_state == "RUNNING":
                return i
    sys.exit(f"No encontré una instancia encendida llamada «{NOMBRE}».")


def abrir_puertos(inst):
    vnics = compute.list_vnic_attachments(inst.compartment_id, instance_id=inst.id).data
    vnic = red.get_vnic(vnics[0].vnic_id).data
    subred = red.get_subnet(vnic.subnet_id).data
    print("IP pública:", vnic.public_ip, flush=True)
    lista = red.get_security_list(subred.security_list_ids[0]).data
    reglas = list(lista.ingress_security_rules)
    faltan = []
    for p in (80, 443):
        ya = any(r.protocol in ("6", "all") and (r.tcp_options is None or (
            r.tcp_options.destination_port_range and
            r.tcp_options.destination_port_range.min <= p <= r.tcp_options.destination_port_range.max))
            and r.source == "0.0.0.0/0" for r in reglas)
        if not ya:
            faltan.append(p)
            reglas.append(oci.core.models.IngressSecurityRule(
                protocol="6", source="0.0.0.0/0", description=f"Hogar HTTPS ({p})",
                tcp_options=oci.core.models.TcpOptions(
                    destination_port_range=oci.core.models.PortRange(min=p, max=p))))
    if faltan:
        red.update_security_list(lista.id, oci.core.models.UpdateSecurityListDetails(
            ingress_security_rules=reglas))
        print("Abrí en la lista de seguridad los puertos:", faltan, flush=True)
    else:
        print("Los puertos 80 y 443 ya estaban abiertos en Oracle.", flush=True)


def ejecutar(inst, nombre, script, espera=900):
    assert len(script.encode()) < 4000, "comando demasiado largo"
    cmd = agente.create_instance_agent_command(m.CreateInstanceAgentCommandDetails(
        compartment_id=inst.compartment_id, display_name=nombre,
        execution_time_out_in_seconds=espera,
        target=m.InstanceAgentCommandTarget(instance_id=inst.id),
        content=m.InstanceAgentCommandContent(
            source=m.InstanceAgentCommandSourceViaTextDetails(source_type="TEXT", text=script),
            output=m.InstanceAgentCommandOutputViaTextDetails(output_type="TEXT")),
    )).data
    for _ in range(espera // 5 + 30):
        time.sleep(5)
        try:
            ex = agente.get_instance_agent_command_execution(cmd.id, inst.id).data
        except oci.exceptions.ServiceError:
            continue
        if ex.lifecycle_state in ("SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELED"):
            texto = getattr(ex.content, "text", "") or ""
            return ex.lifecycle_state, getattr(ex.content, "exit_code", None), texto
    return "SIN_RESPUESTA", None, "El servidor no recogió el comando a tiempo."


def main():
    inst = buscar_instancia()
    print("Instancia:", inst.display_name, flush=True)
    abrir_puertos(inst)

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for f in ("api.py", "instalar.sh"):
            tar.add(AQUI / f, arcname=f)
    datos = base64.b64encode(buf.getvalue()).decode()
    trozos = [datos[i:i + 3200] for i in range(0, len(datos), 3200)]
    print(f"Enviando {len(trozos)} trozos…", flush=True)
    for n, t in enumerate(trozos):
        primero = f"rm -rf {DIR}; mkdir -p {DIR}; " if n == 0 else ""
        est, cod, out = ejecutar(inst, f"hogar-trozo-{n}",
                                 f"#!/bin/bash\n{primero}printf '%s' '{t}' > {DIR}/p{n:03d}\n", 300)
        if est != "SUCCEEDED":
            sys.exit(f"Falló el trozo {n}: {est} {out}")
    dom = "".join(ch for ch in os.environ.get("DOMINIO", "") if ch.isalnum() or ch in ".-")
    instalar = f"""#!/bin/bash
set -o pipefail
cd {DIR} && cat p* | base64 -d | tar xz && rm -f p*
if sudo -n true 2>/dev/null; then
  sudo -n {"DOMINIO=" + dom if dom else ""} bash {DIR}/instalar.sh 2>&1 | tail -n 25
else
  echo "SIN_SUDO: el usuario del agente (ocarun) no puede usar sudo en este servidor."
  exit 3
fi
"""
    est, cod, out = ejecutar(inst, "hogar-instalar", instalar, 900)
    print(out)
    if est != "SUCCEEDED" or cod not in (0, None):
        if "SIN_SUDO" in out:
            print("\nFalta permitir sudo al agente. Ver «Si falla con SIN_SUDO» en el README.")
        sys.exit(1)


if __name__ == "__main__":
    main()
