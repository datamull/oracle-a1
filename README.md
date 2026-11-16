# oracle-a1

Reintenta cada 3 minutos (en tandas de ~27 min lanzadas cada 20 min) crear una instancia **Ampere A1 Always Free** (VM.Standard.A1.Flex, 2 OCPU, 12 GB, 100 GB de disco, Ubuntu 24.04) en Oracle Cloud, hasta que haya capacidad. Cuando la crea, avisa por ntfy y el workflow se desactiva solo.

Secretos necesarios: `OCI_CONFIG`, `OCI_KEY`, `SSH_PUBLIC_KEY`, `NTFY_TOPIC`.
El tamaño y la subred se cambian al inicio de `crear_a1.py`.
