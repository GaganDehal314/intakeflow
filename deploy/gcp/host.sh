#!/bin/bash
# Runs on the machine, as root, started by the units in cloud-init.yaml.
#   prepare   data disk, image, settings, first configuration
#   app       IntakeFlow, in the foreground
#   tunnel    the connection to Cloudflare, in the foreground
#   check     does the configuration read from standard input work?
set -euo pipefail

METADATA=${METADATA:-http://169.254.169.254/computeMetadata/v1}
SECRETS=${SECRETS:-https://secretmanager.googleapis.com/v1}
RUN=${RUN:-/run/intakeflow}
DISK=${DISK:-/dev/disk/by-id/google-intakeflow-data}
MOUNT=${MOUNT:-/mnt/disks/intakeflow}
TENANT=$MOUNT/tenant
CLOUDFLARED=cloudflare/cloudflared:2026.12.2
APP_UID=10001
export DOCKER_CONFIG=$RUN/docker    # the usual place is read-only here

say() { echo "intakeflow: $*"; }
meta() { curl -fsS --retry 5 --retry-connrefused --max-time 20 -H "Metadata-Flavor: Google" "$METADATA/$1"; }
json() { tr -d '\n' | sed -n "s/.*\"$1\"[[:space:]]*:[[:space:]]*\"\([^\"]*\)\".*/\1/p"; }

token() {
  local t
  t=$(meta instance/service-accounts/default/token | json access_token)
  [ -n "$t" ] || { say "no access token from the machine's service account" >&2; return 1; }
  echo "$t"
}

# The token goes to curl through a file descriptor: arguments are visible to every process.
secret() {
  local project t value
  project=$(meta project/project-id)
  t=$(token)
  value=$(curl -fsS --retry 5 --max-time 20 -H @<(echo "Authorization: Bearer $t") "$SECRETS/projects/$project/secrets/$1/versions/latest:access" | json data | base64 -d)
  [ -n "$value" ] || { say "the secret $1 has no value yet: run ./hosting.sh secrets" >&2; return 1; }
  printf '%s' "$value"
}

mount_disk() {
  mountpoint -q "$MOUNT" && return
  [ -e "$DISK" ] || { say "the data disk is not attached" >&2; return 1; }
  local found=0
  blkid -p "$DISK" >/dev/null || found=$?
  # 2 means: nothing on it. Anything else unusual is never formatted.
  case $found in
    0) fsck.ext4 -p "$DISK" || [ $? -le 1 ] || { say "the data disk needs a repair by hand"; return 1; } ;;
    2) say "new data disk, formatting it"; mkfs.ext4 -q -m 0 "$DISK" ;;
    *) say "cannot read the data disk (blkid: $found)"; return 1 ;;
  esac
  mkdir -p "$MOUNT"
  mount -o discard,defaults,nosuid,nodev,noexec "$DISK" "$MOUNT"
}

network() { docker network inspect intakeflow >/dev/null 2>&1 || docker network create intakeflow >/dev/null 2>&1 || docker network inspect intakeflow >/dev/null; }

# An image that is here already is started even when the registry does not answer.
pull() {
  docker image inspect "$1" >/dev/null 2>&1 && return
  case $1 in *-docker.pkg.dev/*) token | docker login -u oauth2accesstoken --password-stdin "https://${1%%/*}" >/dev/null 2>&1 ;; esac
  docker pull -q "$1"
}

image() { meta instance/attributes/app-image; }

settings() {
  local provider
  umask 077
  meta instance/attributes/app-env > "$RUN/app.env.new"
  provider=$(sed -n 's/^INTAKEFLOW_PROVIDER=//p' "$RUN/app.env.new")
  {
    echo
    if [ "$provider" = anthropic ]; then
      echo "ANTHROPIC_API_KEY=$(secret intakeflow-anthropic-key)"
    fi
    if grep -q '^INTAKEFLOW_PASSWORD_LOGIN=false' "$RUN/app.env.new"; then
      echo "INTAKEFLOW_GOOGLE_CLIENT_SECRET=$(secret intakeflow-google-secret)"
    else
      echo "INTAKEFLOW_ADMIN_PASSWORD=$(secret intakeflow-admin-password)"
    fi
  } > "$RUN/secrets.new"
  # An echo hides a failed secret from `set -e`, so look at what came out.
  if grep -q '=$' "$RUN/secrets.new"; then rm -f "$RUN/secrets.new" "$RUN/app.env.new"; return 1; fi
  cat "$RUN/secrets.new" >> "$RUN/app.env.new"
  rm "$RUN/secrets.new"
  mv "$RUN/app.env.new" "$RUN/app.env"
}

# What every container of the app gets: no rights, nothing writable but its folder.
SAFE=(--read-only --tmpfs /tmp:size=256m --cap-drop ALL --security-opt no-new-privileges:true)

# Leave the system and the tunnel their share, so that a huge file ends one reading and not the machine.
app_memory() {
  local total
  total=$(awk '/^MemTotal/ {print int($2 / 1024)}' /proc/meminfo)
  [ $((total - 400)) -ge 400 ] && echo $((total - 400))m || echo 400m
}

prepare() {
  local img
  (umask 077; mkdir -p "$DOCKER_CONFIG")
  mount_disk
  network
  img=$(image)
  pull "$img"
  settings
  mkdir -p "$TENANT"
  chown $APP_UID:$APP_UID "$TENANT"
  if [ ! -e "$TENANT/config.yaml" ]; then
    say "first start, writing the configuration"
    docker run --rm "${SAFE[@]}" -v "$TENANT:/tenant" "$img" intakeflow init /tenant --template starter
  fi
  # Room on the small boot disk: keep this image and the one before it, for the way back.
  docker images --format '{{.Repository}}:{{.Tag}}' "${img%:*}" | grep -vxF "$img" | tail -n +2 | xargs -r docker rmi >/dev/null 2>&1 || true
  docker rm -f intakeflow >/dev/null 2>&1 || true
}

app() {
  local m
  m=$(app_memory)
  exec docker run --rm --name intakeflow --network intakeflow --network-alias app --network-alias app.intakeflow.internal --env-file "$RUN/app.env" "${SAFE[@]}" \
    --memory "$m" --memory-swap "$m" --pids-limit 512 --health-interval 2m --log-driver none \
    -v "$TENANT:/tenant" "$(image)"
}

tunnel() {
  (umask 077; mkdir -p "$DOCKER_CONFIG")
  network
  pull $CLOUDFLARED
  local t
  t=$(secret intakeflow-tunnel-token)
  (umask 077; echo "TUNNEL_TOKEN=$t" > "$RUN/tunnel.env")
  docker rm -f intakeflow-tunnel >/dev/null 2>&1 || true
  exec docker run --rm --name intakeflow-tunnel --network intakeflow --env-file "$RUN/tunnel.env" -e GOMEMLIMIT=100MiB \
    --read-only --cap-drop ALL --security-opt no-new-privileges:true --memory 160m --log-driver none \
    $CLOUDFLARED tunnel --no-autoupdate run
}

check() {
  local new=$TENANT/config.new.yaml
  cat > "$new"
  chown $APP_UID:$APP_UID "$new"
  docker run --rm --env-file "$RUN/app.env" "${SAFE[@]}" -v "$TENANT:/tenant" "$(image)" intakeflow check -c /tenant/config.new.yaml || { rm -f "$new"; return 1; }
  cp -p "$TENANT/config.yaml" "$TENANT/config.before.yaml"
  mv "$new" "$TENANT/config.yaml"
}

case ${1:-} in
  prepare|app|tunnel|check) "$1" ;;
  *) echo "usage: $0 prepare | app | tunnel | check" >&2; exit 2 ;;
esac
