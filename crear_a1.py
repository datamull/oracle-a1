#!/usr/bin/env python3
"""
Reintenta crear una instancia Ampere A1 (Always Free) hasta que Oracle tenga capacidad.
Corre cada 10 minutos en GitHub Actions. Cuando la crea, avisa por ntfy y el workflow se desactiva.
Cuando la crea, avisa por ntfy y deja de intentar.
"""
import datetime as dt
import os
import sys
import urllib.request
from pathlib import Path

import oci

# ----------------------------------------------------------------- configuración
NOMBRE = "datamull-robots"
OCPUS = 2
MEMORIA_GB = 12
DISCO_GB = 100
SUBRED = "subnet-20261101-1952"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")

BASE = Path(__file__).resolve().parent
LISTO = BASE / "CREADA.txt"  # el workflow se desactiva si existe
LOG = BASE / "registro.log"


def log(msg):
    linea = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(linea)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(linea + "\n")


def avisar(titulo, msg):
    log(f"AVISO {titulo}: {msg}")
    if not NTFY_TOPIC:
        return
    try:
        req = urllib.request.Request(f"https://ntfy.sh/{NTFY_TOPIC}", data=msg.encode(),
                                     headers={"Title": titulo})
        urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        log(f"no se pudo avisar: {e}")


def clave_ssh():
    return os.environ["SSH_PUBLIC_KEY"].strip()


def main():
    config = oci.config.from_file()
    tenancy = config["tenancy"]
    compute = oci.core.ComputeClient(config)
    red = oci.core.VirtualNetworkClient(config)
    identidad = oci.identity.IdentityClient(config)

    # ¿Ya existe? (por si se creó en un intento anterior)
    for inst in compute.list_instances(tenancy).data:
        if inst.display_name == NOMBRE and inst.lifecycle_state not in ("TERMINATED", "TERMINATING"):
            LISTO.write_text(inst.id)
            avisar("Oracle: instancia lista", f"{NOMBRE} ya existe ({inst.lifecycle_state}).")
            return 0

    ad = identidad.list_availability_domains(tenancy).data[0].name
    subred = next(s for s in red.list_subnets(tenancy).data if s.display_name == SUBRED)
    imagenes = compute.list_images(
        tenancy, operating_system="Canonical Ubuntu", operating_system_version="24.04",
        shape="VM.Standard.A1.Flex", sort_by="TIMECREATED", sort_order="DESC").data
    imagen = next(i for i in imagenes if "Minimal" not in i.display_name)

    detalles = oci.core.models.LaunchInstanceDetails(
        compartment_id=tenancy,
        availability_domain=ad,
        display_name=NOMBRE,
        shape="VM.Standard.A1.Flex",
        shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(
            ocpus=OCPUS, memory_in_gbs=MEMORIA_GB),
        source_details=oci.core.models.InstanceSourceViaImageDetails(
            image_id=imagen.id, boot_volume_size_in_gbs=DISCO_GB),
        create_vnic_details=oci.core.models.CreateVnicDetails(
            subnet_id=subred.id, assign_public_ip=True, display_name=NOMBRE),
        metadata={"ssh_authorized_keys": clave_ssh()},
    )
    try:
        inst = compute.launch_instance(detalles).data
    except oci.exceptions.ServiceError as e:
        if "capacity" in (e.message or "").lower() or e.status in (429, 500):
            log(f"Sin capacidad todavía ({e.status} {e.code}).")
            return 2
        avisar("Oracle: error al crear instancia", f"{e.status} {e.code}: {e.message}")
        return 1

    LISTO.write_text(inst.id)
    avisar("Oracle: ¡instancia creada!",
           f"{NOMBRE} ({OCPUS} OCPU, {MEMORIA_GB} GB). Mira su IP pública en la consola.")
    return 0


def bucle():
    """Intenta cada INTERVALO segundos durante MINUTOS minutos (GitHub no lanza
    los horarios cada 10 min de forma confiable, así que cada ejecución hace varios intentos)."""
    import time
    minutos = int(os.environ.get("MINUTOS", "0"))
    intervalo = int(os.environ.get("INTERVALO", "180"))
    fin = time.time() + minutos * 60
    intento = 0
    while True:
        intento += 1
        try:
            r = main()
        except Exception as e:
            log(f"ERROR inesperado: {e!r}")
            r = 1
        if r != 2 or time.time() + intervalo > fin:
            return 0 if r == 2 else r
        log(f"Intento {intento} sin suerte; siguiente en {intervalo // 60} min.")
        time.sleep(intervalo)


if __name__ == "__main__":
    sys.exit(bucle())
