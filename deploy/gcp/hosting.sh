#!/usr/bin/env bash
# IntakeFlow on one small Google Cloud machine behind a Cloudflare Tunnel. See README.md in this folder.
# Works with the bash 3.2 of macOS. Every step looks first at what is there, so it can be run again at any time.
set -euo pipefail
cd "$(dirname "$0")"

usage() {
  cat <<'T'
usage: ./hosting.sh COMMAND

  plan          show every change `up` would make, without making any
  up            create or complete the installation
  secrets       ask for the API key, the tunnel token and Google's client secret, and store them in Google's Secret Manager
  password      with SIGN_IN=password: show the first administrator's password
  update        build the committed source and switch to it; `update TAG` goes to an image built before
  settings      hand over changes made in settings.env (who may in, limit, company, time zone)
  config-get    save the configuration of the installation as ./config.yaml
  config-put    check ./config.yaml on the machine, and use it if it is right
  status        the machine, the two services, disk and memory
  selftest      try the whole way of a document in a copy beside the real site; costs a few cents
  tab NAME [TEMPLATE]  add a tab for a client to the sidebar; TEMPLATE says what its documents are (starter, bill_of_lading ...)
  logs          the last 100 lines of both services; `logs -f` follows
  snapshots     the daily copies of the data disk
  restart       restart both services
  remove        delete the whole Google Cloud project
T
}

die() { echo "hosting: $*" >&2; exit 1; }
step() { echo; echo "== $*"; }

SETTINGS=${SETTINGS:-settings.env}
DRY=${DRY:-}
VM=intakeflow
DISK=intakeflow-data
NET=intakeflow
REPO=intakeflow
SCHEDULE=intakeflow-daily

load() {
  [ -f "$SETTINGS" ] || die "copy settings.env.example to settings.env and fill it in"
  # Read as plain NAME=value lines, never run as a script.
  local line name value
  unset PROJECT_ID BILLING_ACCOUNT BUDGET ZONE MACHINE_TYPE HOSTNAME ADMIN_EMAIL COMPANY TIMEZONE PROVIDER DAILY_LIMIT_USD READING SIGN_IN ALLOWED_EMAILS GOOGLE_CLIENT_ID
  while IFS= read -r line || [ -n "$line" ]; do
    line=${line%$'\r'}
    case $line in ''|\#*) continue ;; esac
    name=${line%%=*}; value=${line#*=}
    case $name in
      PROJECT_ID|BILLING_ACCOUNT|BUDGET|ZONE|MACHINE_TYPE|HOSTNAME|ADMIN_EMAIL|COMPANY|TIMEZONE|PROVIDER|DAILY_LIMIT_USD|READING|SIGN_IN|ALLOWED_EMAILS|GOOGLE_CLIENT_ID) printf -v "$name" '%s' "$value" ;;
      *) die "settings.env: $name is not a setting" ;;
    esac
  done < "$SETTINGS"
  for name in PROJECT_ID BILLING_ACCOUNT BUDGET ZONE MACHINE_TYPE HOSTNAME ADMIN_EMAIL COMPANY TIMEZONE PROVIDER DAILY_LIMIT_USD READING SIGN_IN; do
    [ -n "${!name:-}" ] || die "settings.env: $name is empty"
  done
  [[ $PROJECT_ID =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] || die "PROJECT_ID: 6 to 30 small letters, digits and dashes, starting with a letter"
  [[ $ZONE =~ ^[a-z]+-[a-z]+[0-9]+-[a-z]$ ]] || die "ZONE looks like us-central1-a"
  [[ $HOSTNAME =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]] || die "HOSTNAME is the bare address, like intake.example.com"
  [[ $ADMIN_EMAIL == *?@?*.?* ]] || die "ADMIN_EMAIL is not an email address"
  [[ $BUDGET =~ ^[0-9]+(\.[0-9]+)?[A-Z]{3}$ ]] || die "BUDGET looks like 1000INR"
  [[ $DAILY_LIMIT_USD =~ ^[0-9]+(\.[0-9]+)?$ ]] || die "DAILY_LIMIT_USD is a number"
  [[ $PROVIDER == anthropic || $PROVIDER == vertex ]] || die "PROVIDER is anthropic or vertex"
  [[ $READING == economy || $READING == full ]] || die "READING is economy or full"
  case $SIGN_IN in
    password) ;;
    google)
      [[ ${ALLOWED_EMAILS:-} == *?@?*.?* ]] || die "ALLOWED_EMAILS: who may sign in with Google"
      # The project has to exist before Google gives out a client id, so `plan` and the first `up` go without it.
      [[ -z ${GOOGLE_CLIENT_ID:-} || $GOOGLE_CLIENT_ID == *.apps.googleusercontent.com ]] || die "GOOGLE_CLIENT_ID ends in .apps.googleusercontent.com" ;;
    *) die "SIGN_IN is google or password" ;;
  esac
  REGION=${ZONE%-*}
  REGISTRY=$REGION-docker.pkg.dev/$PROJECT_ID/$REPO/intakeflow
  RUNNER=intakeflow-run@$PROJECT_ID.iam.gserviceaccount.com
  BUILDER=intakeflow-build@$PROJECT_ID.iam.gserviceaccount.com
}

g() { gcloud --project "$PROJECT_ID" --quiet "$@"; }
# A change: shown, and made unless this is only the plan.
do_() { printf '   gcloud'; printf ' %q' "$@"; echo; [ -n "$DRY" ] || g "$@" >/dev/null; }
# Is it there? Only "not found" counts as no; any other trouble stops the script.
there() {
  if [ -n "$DRY" ]; then return 1; fi
  local out
  if out=$(g "$@" --format='value(name)' 2>&1); then return 0; fi
  case $(printf '%s' "$out" | tr '[:upper:]_' '[:lower:] ') in *"not found"*|*"does not exist"*) return 1 ;; esac
  echo "$out" >&2
  die "could not look at: $*"
}
ensure() {  # ensure "title" look... -- create...
  local title=$1 look
  shift
  look=()
  while [ "$1" != -- ]; do look+=("$1"); shift; done
  shift
  step "$title"
  if there "${look[@]}"; then echo "   there already"; else do_ "$@"; fi
}
# New service accounts and roles take a moment until every part of Google Cloud knows them.
patiently() {
  local n
  for n in 1 2 3 4 5 6; do
    if do_ "$@"; then return; fi
    [ "$n" = 6 ] || { echo "   not ready yet, trying again"; sleep "${PAUSE:-10}"; }
  done
  die "gave up: $*"
}

project_label() { gcloud projects describe "$PROJECT_ID" --format='value(labels.app)' 2>/dev/null; }
ours() { [ "$(project_label || true)" = intakeflow ] || die "$PROJECT_ID is not a project this script made. It touches no other project."; }

project() {
  step "Project $PROJECT_ID"
  if [ -z "$DRY" ] && gcloud projects describe "$PROJECT_ID" >/dev/null 2>&1; then
    ours; echo "   there already"
  else
    printf '   gcloud projects create %s --labels app=intakeflow\n' "$PROJECT_ID"
    [ -n "$DRY" ] || gcloud projects create "$PROJECT_ID" --name IntakeFlow --labels app=intakeflow --quiet >/dev/null
  fi
  step "Billing"
  do_ billing projects link "$PROJECT_ID" --billing-account "$BILLING_ACCOUNT"
  step "Services"
  do_ services enable compute.googleapis.com secretmanager.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
    iap.googleapis.com oslogin.googleapis.com billingbudgets.googleapis.com
  [ "$PROVIDER" != vertex ] || do_ services enable aiplatform.googleapis.com
}

budget() {
  step "Budget alert at $BUDGET a month"
  local number
  if [ -z "$DRY" ]; then
    number=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
    # A lookup that fails must not pass for "none": that would make a second budget. A new project is refused for a minute or so.
    local have n
    for n in 1 2 3 4 5 6; do
      if have=$(g billing budgets list --billing-account "$BILLING_ACCOUNT" --billing-project "$PROJECT_ID" --filter "displayName=intakeflow-$PROJECT_ID" --format='value(name)' 2>&1); then break; fi
      [ "$n" != 6 ] || { echo "$have" >&2; die "could not look at the budgets"; }
      echo "   not ready yet, trying again"; sleep "${PAUSE:-10}"
    done
    case $have in *budgets/*) echo "   there already"; return ;; esac
  fi
  patiently billing budgets create --billing-account "$BILLING_ACCOUNT" --billing-project "$PROJECT_ID" --display-name "intakeflow-$PROJECT_ID" \
    --budget-amount "$BUDGET" --filter-projects "projects/${number:-$PROJECT_ID}" \
    --threshold-rule percent=0.5 --threshold-rule percent=0.9 --threshold-rule percent=1.0
}

role() { patiently projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$1" --role "$2" --condition None; }

identities() {
  ensure "Identity of the machine" iam service-accounts describe "$RUNNER" -- iam service-accounts create intakeflow-run --display-name "IntakeFlow machine"
  ensure "Identity of the builds" iam service-accounts describe "$BUILDER" -- iam service-accounts create intakeflow-build --display-name "IntakeFlow builds"
  step "What they may do"
  role "$BUILDER" roles/cloudbuild.builds.builder
  role "$RUNNER" roles/artifactregistry.reader
  [ "$PROVIDER" != vertex ] || role "$RUNNER" roles/aiplatform.user
  local me
  if [ -n "$DRY" ]; then me=you; else me=$(gcloud config get-value account 2>/dev/null); fi
  patiently projects add-iam-policy-binding "$PROJECT_ID" --member "user:$me" --role roles/iap.tunnelResourceAccessor --condition None
}

secret_names() { [ "$PROVIDER" = vertex ] || echo intakeflow-anthropic-key; echo intakeflow-tunnel-token; [ "$SIGN_IN" = google ] && echo intakeflow-google-secret || echo intakeflow-admin-password; }
has_value() { [ -n "$(g secrets versions list "$1" --filter 'state=ENABLED' --limit 1 --format='value(name)')" ]; }

secret_shells() {
  local s
  for s in $(secret_names); do
    ensure "Secret $s" secrets describe "$s" -- secrets create "$s" --replication-policy automatic
    patiently secrets add-iam-policy-binding "$s" --member "serviceAccount:$RUNNER" --role roles/secretmanager.secretAccessor
  done
  [ "$SIGN_IN" = password ] || return 0
  step "A password for $ADMIN_EMAIL"
  if [ -n "$DRY" ]; then echo "   made at random and stored as a secret, not shown"
  elif has_value intakeflow-admin-password; then echo "   there already"
  else
    # 24 letters and digits, from the machine's random source, straight into the store.
    openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | cut -c1-24 | tr -d '\n' | g secrets versions add intakeflow-admin-password --data-file=- >/dev/null
    echo "   stored. ./hosting.sh password shows it"
  fi
}

ask_secret() {  # name, question, how it must start
  local v
  printf '%s\n(input stays hidden, Enter keeps what is stored): ' "$2"
  IFS= read -rs v; echo
  [ -n "$v" ] || { echo "   unchanged"; return; }
  v=$(printf '%s' "$v" | tr -d '[:space:]')
  case $v in "$3"*) ;; *) die "that does not look right, it should start with $3" ;; esac
  printf '%s' "$v" | g secrets versions add "$1" --data-file=- >/dev/null
  echo "   stored"
}

secrets() {
  [ -t 0 ] || [ -n "${FROM_TEST:-}" ] || die "run this yourself in a terminal: it asks for your keys, which nobody else should see"
  ours
  [ "$PROVIDER" = vertex ] || ask_secret intakeflow-anthropic-key "API key from console.anthropic.com" sk-ant-
  ask_secret intakeflow-tunnel-token "Tunnel token from Cloudflare (the long text after --token)" eyJ
  [ "$SIGN_IN" = password ] || ask_secret intakeflow-google-secret "Client secret from Google (README.md, step 3)" GOCSPX-
  echo "Next: ./hosting.sh up, or ./hosting.sh restart if the machine runs already"
}

missing_secrets() {
  local s
  for s in $(secret_names); do has_value "$s" || printf '%s ' "$s"; done
}

# Google puts a network called "default" into every new project, open to the internet for SSH and RDP. Nothing here uses it.
no_default_network() {
  step "Google's open default network"
  if [ -n "$DRY" ]; then echo "   removed, with its firewall rules"; return; fi
  if ! there compute networks describe default; then echo "   gone already"; return; fi
  local rules
  rules=$(g compute firewall-rules list --filter 'network~/default$' --format='value(name)')
  # shellcheck disable=SC2086  # one word for each rule
  [ -z "$rules" ] || do_ compute firewall-rules delete $rules
  do_ compute networks delete default
}

network() {
  ensure "Network" compute networks describe $NET -- compute networks create $NET --subnet-mode custom
  ensure "Subnet" compute networks subnets describe $NET --region "$REGION" -- \
    compute networks subnets create $NET --network $NET --region "$REGION" --range 10.10.0.0/28 --enable-private-ip-google-access
  # No rule lets the internet in. This one is Google's own gate for `gcloud compute ssh`, which checks your Google account.
  ensure "Maintenance access through Google's identity gate" compute firewall-rules describe intakeflow-iap-ssh -- \
    compute firewall-rules create intakeflow-iap-ssh --network $NET --direction INGRESS --allow tcp:22 --source-ranges 35.235.240.0/20
}

registry() {
  ensure "Image store" artifacts repositories describe $REPO --location "$REGION" -- \
    artifacts repositories create $REPO --location "$REGION" --repository-format docker
  step "Keep the last three images"
  do_ artifacts repositories set-cleanup-policies $REPO --location "$REGION" --policy "$PWD/image-cleanup.json" --no-dry-run
}

tag() { git rev-parse --short=12 HEAD; }

# Only what is committed is sent: never settings.env, keys or documents that lie in the folder.
build() {
  local t tmp
  t=$(tag)
  IMAGE=$REGISTRY:$t
  step "Image $t"
  if there artifacts docker images describe "$IMAGE"; then echo "   built already"; return; fi
  tmp=$(mktemp -d)
  # shellcheck disable=SC2064  # the folder of now
  trap "rm -rf '$tmp'" EXIT
  git -C "$(git rev-parse --show-toplevel)" archive --format tar.gz -o "$tmp/source.tar.gz" HEAD
  patiently builds submit "$tmp/source.tar.gz" --config cloudbuild.yaml --region "$REGION" --service-account "projects/$PROJECT_ID/serviceAccounts/$BUILDER" \
    --default-buckets-behavior regional-user-owned-bucket --substitutions "_IMAGE=$IMAGE"
}

app_env() {
  cat <<T
INTAKEFLOW_COMPANY=$COMPANY
INTAKEFLOW_TIMEZONE=$TIMEZONE
INTAKEFLOW_PROVIDER=$PROVIDER
INTAKEFLOW_DAILY_LIMIT_USD=$DAILY_LIMIT_USD
INTAKEFLOW_PUBLIC_URL=https://$HOSTNAME
INTAKEFLOW_ADMIN_EMAIL=$ADMIN_EMAIL
INTAKEFLOW_READING=$READING
T
  [ "$SIGN_IN" = password ] || printf '%s\n' INTAKEFLOW_PASSWORD_LOGIN=false "INTAKEFLOW_GOOGLE_CLIENT_ID=${GOOGLE_CLIENT_ID:-}" "INTAKEFLOW_ALLOWED_EMAILS=$ALLOWED_EMAILS"
  [ "$PROVIDER" != vertex ] || echo "GOOGLE_CLOUD_PROJECT=$PROJECT_ID"
}

machine() {
  ensure "Data disk, 10 GB" compute disks describe $DISK --zone "$ZONE" -- compute disks create $DISK --zone "$ZONE" --size 10GB --type pd-standard
  ensure "A copy every day, kept for 7 days" compute resource-policies describe $SCHEDULE --region "$REGION" -- \
    compute resource-policies create snapshot-schedule $SCHEDULE --region "$REGION" --daily-schedule --start-time 21:00 --max-retention-days 7 \
    --on-source-disk-delete keep-auto-snapshots --storage-location "$REGION"
  step "Copies of the data disk"
  if [ -z "$DRY" ] && [ -n "$(g compute disks describe $DISK --zone "$ZONE" --format='value(resourcePolicies)')" ]; then echo "   on already"
  else do_ compute disks add-resource-policies $DISK --zone "$ZONE" --resource-policies $SCHEDULE; fi

  local env
  env=$(mktemp)
  app_env > "$env"
  if there compute instances describe $VM --zone "$ZONE"; then
    step "Machine"; echo "   there already, handing over the current settings"
    do_ compute instances add-metadata $VM --zone "$ZONE" --metadata "app-image=$IMAGE" \
      --metadata-from-file "user-data=cloud-init.yaml,host-script=host.sh,app-env=$env"
  else
    step "Machine $MACHINE_TYPE in $ZONE"
    patiently compute instances create $VM --zone "$ZONE" --machine-type "$MACHINE_TYPE" --subnet $NET \
      --image-family cos-stable --image-project cos-cloud --boot-disk-size 10GB --boot-disk-type pd-standard \
      --disk "name=$DISK,device-name=$DISK,mode=rw,boot=no,auto-delete=no" \
      --service-account "$RUNNER" --scopes cloud-platform --shielded-secure-boot --shielded-vtpm --shielded-integrity-monitoring \
      --metadata "app-image=$IMAGE,enable-oslogin=TRUE,cos-update-strategy=update_enabled,block-project-ssh-keys=TRUE" \
      --metadata-from-file "user-data=cloud-init.yaml,host-script=host.sh,app-env=$env"
    CREATED=1
  fi
  rm -f "$env"
}

on() { g compute ssh $VM --zone "$ZONE" --tunnel-through-iap --command "$1"; }
restart() { on 'sudo systemctl restart intakeflow intakeflow-tunnel'; }

yes_please() {
  [ -z "${YES:-}" ] || return 0
  local a
  printf '%s Type yes: ' "$1"; read -r a
  [ "$a" = yes ] || die "nothing was changed"
}

up() {
  if [ -z "$DRY" ]; then
    yes_please "This creates the project $PROJECT_ID and a machine that costs money (see README.md, \"What it costs\")."
  fi
  CREATED=
  project; budget; identities; secret_shells; no_default_network; network; registry
  if [ -z "$DRY" ]; then
    local m
    m=$(missing_secrets)
    [ "$SIGN_IN" = password ] || [ -n "${GOOGLE_CLIENT_ID:-}" ] || m="${m}GOOGLE_CLIENT_ID (in settings.env)"
    if [ -n "$m" ]; then
      step "Your turn"
      echo "   Still without a value: $m"
      echo "   Set up the sign-in at Google and the tunnel at Cloudflare (README.md, steps 3 and 4), run ./hosting.sh secrets, then ./hosting.sh up again."
      exit 3
    fi
  fi
  build
  machine
  [ -z "$DRY" ] || { echo; echo "Nothing was changed. This is the plan for a new installation."; return; }
  if [ -n "$CREATED" ]; then echo; echo "The machine starts now. In about five minutes: https://$HOSTNAME"
  else restart; echo; echo "Running: https://$HOSTNAME"; fi
}

update() {
  ours
  if [ -n "${1:-}" ]; then
    IMAGE=$REGISTRY:$1
    there artifacts docker images describe "$IMAGE" || die "there is no image $1; have: $(g artifacts docker tags list "$REGISTRY" --format='value(tag)' | tr '\n' ' ')"
  else build; fi
  CREATED=
  machine
  restart
  echo; echo "Running ${IMAGE##*:}. Back to an earlier one: ./hosting.sh update TAG"
}

settings() { ours; local env; env=$(mktemp); app_env > "$env"; do_ compute instances add-metadata $VM --zone "$ZONE" --metadata-from-file "app-env=$env"; rm -f "$env"; restart; }

config_get() { ours; [ ! -e config.yaml ] || die "config.yaml is here already, move it away first"; on 'sudo cat /mnt/disks/intakeflow/tenant/config.yaml' > config.yaml; echo "saved as deploy/gcp/config.yaml"; }
config_put() {
  ours
  [ -s config.yaml ] || die "no config.yaml here"
  on 'sudo bash /run/intakeflow/app.sh check' < config.yaml || die "not used, the installation runs on as before"
  restart
  echo "in use. The one before is on the machine as config.before.yaml"
}

status() {
  ours
  g compute instances describe $VM --zone "$ZONE" --format='value(status,machineType.basename(),lastStartTimestamp)'
  # shellcheck disable=SC2016  # runs over there
  on 'for u in intakeflow intakeflow-tunnel; do echo "$u: $(systemctl is-active $u)"; done
      sudo docker ps --format "{{.Names}}  {{.Status}}  {{.Image}}"; df -h /mnt/disks/intakeflow | tail -1; free -m | sed -n 2p'
}

selftest() {
  ours
  echo "Reading three sample documents in a copy that is deleted afterwards. This takes a few minutes."
  # shellcheck disable=SC2016  # runs over there
  tar cf - selftest.sh selftest.py | on 'd=$(mktemp -d) && tar xf - -C "$d" && sudo bash "$d/selftest.sh" "$d/selftest.py"; r=$?; rm -rf "$d"; exit $r'
}

tab() {
  local name=${1:-} template=${2:-starter}
  [ -n "$name" ] || die 'usage: ./hosting.sh tab "Name of the client" [template]'
  [[ $template =~ ^[a-z_]+$ ]] || die "a template name has small letters and _ only"
  ours
  on "sudo docker exec intakeflow intakeflow tab $(printf %q "$name") -c /tenant/config.yaml --template $template"
}

remove() {
  ours
  echo "This deletes $PROJECT_ID with every document, value and copy in it. Google keeps a deleted project for 30 days, then it is gone for good."
  printf 'Type the project id to go on: '
  local a; read -r a
  [ "$a" = "$PROJECT_ID" ] || die "nothing was changed"
  gcloud projects delete "$PROJECT_ID" --quiet
  echo "Deleted. Also remove the tunnel and the address (or the Worker) at Cloudflare, and the API key at Anthropic."
}

command=${1:-}
case $command in
  ''|-h|--help|help) usage; exit 0 ;;
  plan|up|secrets|password|update|settings|config-get|config-put|status|selftest|tab|logs|snapshots|restart|remove) shift ;;
  *) usage >&2; exit 2 ;;
esac
load
command -v gcloud >/dev/null || die "gcloud is not installed: https://cloud.google.com/sdk/docs/install"
case $command in
  plan) DRY=1; up ;;
  password) [ "$SIGN_IN" = password ] || die "people sign in with Google here, there is no password"; ours; [ -t 1 ] || [ -n "${FROM_TEST:-}" ] || die "run this yourself in a terminal"; g secrets versions access latest --secret intakeflow-admin-password; echo ;;
  config-get) config_get ;;
  config-put) config_put ;;
  logs) ours; [ "${1:-}" = -f ] && f=-f || f=; on "sudo journalctl -u intakeflow -u intakeflow-tunnel -n 100 --no-pager $f" ;;
  snapshots) ours; g compute snapshots list --filter "sourceDisk~$DISK" --format 'table(name,creationTimestamp,storageBytes)' ;;
  restart) ours; restart ;;
  *) "$command" "$@" ;;
esac
