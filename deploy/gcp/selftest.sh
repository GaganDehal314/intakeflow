#!/bin/bash
# Run on the machine by `hosting.sh selftest`: a second IntakeFlow beside the real one, with a folder and network of its own and no port,
# gone afterwards. It reads three sample documents with the real key. The real site and its data are not touched.
set -euo pipefail
E=${E:-/run/selftest.env}; N=intakeflow-selftest
IMG=${IMG:-$(docker inspect -f '{{.Config.Image}}' intakeflow)}; ENVF=${ENVF:-/run/intakeflow/app.env}
D=$(mktemp -d "${BASE:-/var/tmp}/selftest.XXXXXX"); PW=$(head -c 18 /dev/urandom | base64 | tr -dc A-Za-z0-9)x9
bad=0
trap 'docker rm -f $N >/dev/null 2>&1 || true; docker network rm $N >/dev/null 2>&1 || true; rm -rf "$D" "$E"' EXIT
chown 10001:10001 "$D"; docker network create $N >/dev/null
(umask 077; printf '%s\n' INTAKEFLOW_PASSWORD_LOGIN=true INTAKEFLOW_GOOGLE_CLIENT_ID= INTAKEFLOW_ALLOWED_EMAILS= INTAKEFLOW_PUBLIC_URL= INTAKEFLOW_ADMIN_EMAIL=tester@example.com "INTAKEFLOW_ADMIN_PASSWORD=$PW" INTAKEFLOW_DAILY_LIMIT_USD=1.5 > "$E")
S=(--read-only --tmpfs /tmp:size=64m --cap-drop ALL --security-opt no-new-privileges:true --network "$N" --memory 340m --memory-swap 340m --env-file "$ENVF" --env-file "$E" -v "$D:/tenant")
docker run --rm "${S[@]}" "$IMG" intakeflow init /tenant --template starter >/dev/null
docker run -d --name $N "${S[@]}" "$IMG" >/dev/null
rm -f "$E"
docker exec -i $N python - < "$1" || { echo "--- log of the test copy"; docker logs --tail 40 $N 2>&1; bad=1; }
docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' intakeflow $N 2>/dev/null || true
echo "real site still healthy: $(docker inspect -f '{{.State.Health.Status}}' intakeflow 2>/dev/null)"
exit $bad
