#!/bin/bash
# Despertador puntual de los robots de CrossFit (corre cada minuto en datamull-web).
# Hora de Quebec. 1=lunes ... 7=domingo
#   Inscribir (3 min antes de que abra la reserva): vie/sáb/dom/lun 16:57, mar 16:27, mié 09:57
#   Preguntar (1 h antes del límite para salirse):   lun-jue 14:00, vie 13:30, sáb 07:00
# Uso manual: lanzar.sh forzar confirmar|reservar
D="$(dirname "$0")"
AHORA=$(TZ=America/Toronto date +%u-%H:%M)
if [ "$1" = "forzar" ]; then
  W="$2"
else
  case "$AHORA" in
    [1-4]-14:00|5-13:30|6-07:00) W=confirmar ;;
    [5671]-16:57|2-16:27|3-09:57) W=reservar ;;
    *) exit 0 ;;
  esac
fi
for i in 1 2 3; do
  CODE=$(curl -s -o /dev/null -w '%{http_code}' -m 20 -X POST \
    -H "Authorization: Bearer $(cat "$D/token")" \
    -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/datamull/fliip-bot/actions/workflows/$W.yml/dispatches" \
    -d '{"ref":"main","inputs":{"modo":"auto"}}')
  [ "$CODE" = "204" ] && break
  sleep 20
done
echo "$(date -u +%FT%TZ) $AHORA $W -> HTTP $CODE" >> "$D/registro.log"
tail -n 200 "$D/registro.log" > "$D/r.tmp" && mv "$D/r.tmp" "$D/registro.log"
