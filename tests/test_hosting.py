"""deploy/gcp without Google Cloud: a stand-in for gcloud, and one for the machine's metadata, Secret Manager and docker."""

import base64
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
from pathlib import Path

import pytest
import yaml

from intakeflow.config import load_config

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "deploy" / "gcp"
pytestmark = pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash") or not shutil.which("git"), reason="bash and git")

GOOD = {
    "PROJECT_ID": "acme-intake-1", "BILLING_ACCOUNT": "0A-0B-0C", "BUDGET": "1000INR", "ZONE": "us-central1-a", "MACHINE_TYPE": "e2-micro",
    "HOSTNAME": "intake.example.com", "ADMIN_EMAIL": "admin@example.com", "COMPANY": "Acme & Sons: Foods", "TIMEZONE": "Asia/Kolkata",
    "PROVIDER": "anthropic", "DAILY_LIMIT_USD": "5", "READING": "economy", "SIGN_IN": "google", "ALLOWED_EMAILS": "me@example.com",
    "GOOGLE_CLIENT_ID": "1-a.apps.googleusercontent.com",
}
KEY, TUNNEL, GOOGLE = "sk-ant-not-real", "eyJub3QiOiJyZWFsIn0=", "GOCSPX-not-real"


def script(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(0o755)


class Kit:
    """The scripts in a repository of their own, so that the test does not depend on what is committed here."""

    def __init__(self, tmp: Path):
        self.repo, self.fake, bin_ = tmp / "repo", tmp / "fake", tmp / "bin"
        for d in (self.fake, bin_):
            d.mkdir()
        shutil.copytree(KIT, self.repo / "deploy" / "gcp", ignore=shutil.ignore_patterns("settings.env", "config.yaml", "node_modules"))
        self.dir = self.repo / "deploy" / "gcp"
        for cmd in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x"]):
            subprocess.run(["git", *cmd], cwd=self.repo, check=True)
        script(bin_ / "gcloud", f'#!/bin/sh\nexec "{sys.executable}" "{ROOT / "tests" / "fake_gcloud.py"}" "$@"\n')
        self.env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "FAKE_GCLOUD": str(self.fake), "PAUSE": "0", "YES": "1", "FROM_TEST": "1"}
        self.settings()

    def settings(self, **change: str) -> None:
        (self.dir / "settings.env").write_text("# mine\n" + "".join(f"{k}={v}\n" for k, v in {**GOOD, **change}.items()))

    def run(self, *args: str, typed: str = "", **env: str) -> subprocess.CompletedProcess:
        return subprocess.run([str(self.dir / "hosting.sh"), *args], check=False, input=typed, capture_output=True, text=True, env={**self.env, **env}, timeout=60)

    def calls(self) -> list[dict]:
        f = self.fake / "calls.jsonl"
        out = [json.loads(ln) for ln in f.read_text().splitlines()] if f.exists() else []
        f.unlink(missing_ok=True)
        return out

    def lines(self) -> list[str]:
        return [" ".join(c["args"]) for c in self.calls()]

    def install(self) -> None:
        assert self.run("up").returncode == 3
        assert self.run("secrets", typed=f"{KEY}\n{TUNNEL}\n{GOOGLE}\n").returncode == 0
        r = self.run("up")
        assert r.returncode == 0, r.stderr


@pytest.fixture()
def kit(tmp_path):
    return Kit(tmp_path)


def test_the_plan_changes_nothing(kit):
    r = kit.run("plan")
    assert r.returncode == 0, r.stderr
    assert "compute instances create intakeflow" in r.stdout and "Nothing was changed" in r.stdout
    assert kit.calls() == []


def test_up_waits_for_the_keys_then_builds_the_machine_once(kit):
    first = kit.run("up")
    assert first.returncode == 3 and "intakeflow-anthropic-key intakeflow-tunnel-token" in first.stdout
    assert not any("instances create" in ln or "builds submit" in ln for ln in kit.lines())

    said = kit.run("secrets", typed=f"{KEY}\n{TUNNEL}\n{GOOGLE}\n")
    assert said.returncode == 0, said.stderr
    kept = json.loads((kit.fake / "state.json").read_text())["secrets"]
    assert kept["intakeflow-anthropic-key"] == KEY and kept["intakeflow-tunnel-token"] == TUNNEL
    assert kept["intakeflow-google-secret"] == GOOGLE and "intakeflow-admin-password" not in kept
    kit.calls()

    second = kit.run("up")
    assert second.returncode == 0 and "https://intake.example.com" in second.stdout
    lines = kit.lines()
    assert sum("instances create" in ln for ln in lines) == 1
    assert not any("projects create" in ln or "networks create" in ln for ln in lines), "what was there is made again"
    assert "INTAKEFLOW_COMPANY=Acme & Sons: Foods\n" in (kit.fake / "app.env").read_text()

    third = kit.run("up")
    assert third.returncode == 0, third.stderr
    assert not any(" create" in ln or "builds submit" in ln for ln in kit.lines())


def test_keys_are_never_shown_or_passed_as_arguments(kit):
    kit.run("up")
    out = kit.run("secrets", typed=f"{KEY}\n{TUNNEL}\n{GOOGLE}\n")
    shown = out.stdout + out.stderr + "\n".join(kit.lines()) + (kit.run("up").stdout) + "\n".join(kit.lines())
    for secret in (KEY, TUNNEL, GOOGLE):
        assert secret not in shown
    assert not any(s in (kit.fake / "app.env").read_text() for s in (KEY, TUNNEL, GOOGLE))


def test_only_the_named_people_are_handed_over(kit):
    kit.install()
    env = (kit.fake / "app.env").read_text()
    assert "INTAKEFLOW_PASSWORD_LOGIN=false\n" in env and "INTAKEFLOW_ALLOWED_EMAILS=me@example.com\n" in env


def test_without_a_client_id_no_machine_is_made(kit):
    kit.settings(GOOGLE_CLIENT_ID="")
    kit.run("up")
    kit.run("secrets", typed=f"{KEY}\n{TUNNEL}\n{GOOGLE}\n")
    r = kit.run("up")
    assert r.returncode == 3 and "GOOGLE_CLIENT_ID" in r.stdout and not any("instances create" in ln for ln in kit.lines())


def test_passwords_instead_of_google(kit):
    kit.settings(SIGN_IN="password", ALLOWED_EMAILS="", GOOGLE_CLIENT_ID="")
    kit.run("up")
    assert kit.run("secrets", typed=f"{KEY}\n{TUNNEL}\n").returncode == 0
    r = kit.run("up")
    password = json.loads((kit.fake / "state.json").read_text())["secrets"]["intakeflow-admin-password"]
    assert r.returncode == 0 and len(password) == 24 and password not in r.stdout + "".join(kit.lines())
    assert kit.run("password").stdout.strip() == password


def test_nothing_from_the_internet_reaches_the_machine(kit):
    rules = [ln for ln in kit.run("plan").stdout.splitlines() if "firewall-rules create" in ln]
    assert len(rules) == 1 and "--source-ranges 35.235.240.0/20" in rules[0] and "tcp:22" in rules[0]


def test_googles_open_network_is_removed_once(kit):
    kit.run("up")
    lines = kit.lines()
    assert "compute firewall-rules delete default-allow-ssh default-allow-rdp" in lines and "compute networks delete default" in lines
    kit.run("up")
    assert not any(" delete " in ln for ln in kit.lines())


def test_a_failed_look_at_the_budgets_makes_no_second_one(kit):
    r = kit.run("up", FAKE_DENIED="budgets list")
    assert r.returncode == 1 and "could not look at the budgets" in r.stderr
    assert not any("budgets create" in ln for ln in kit.lines())


def test_only_committed_files_are_sent(kit):
    (kit.repo / "my-key.env").write_text(KEY)
    kit.install()
    with tarfile.open(kit.fake / "source.tar.gz") as t:
        names = t.getnames()
    assert "deploy/gcp/hosting.sh" in names
    assert not any("my-key" in n or n.endswith("settings.env") for n in names)


def test_a_project_of_somebody_else_is_left_alone(kit):
    (kit.fake / "state.json").write_text(json.dumps({"things": [], "label": "", "secrets": {}}))
    for command in ("up", "secrets", "update", "remove", "settings"):
        r = kit.run(command, typed="acme-intake-1\n")
        assert r.returncode == 1 and "touches no other project" in r.stderr, command
    assert all(ln.startswith("projects describe") for ln in kit.lines())


def test_trouble_is_not_taken_for_missing(kit):
    r = kit.run("up", FAKE_DENIED="networks describe")
    assert r.returncode == 1 and "PERMISSION_DENIED" in r.stderr
    assert not any("networks create" in ln for ln in kit.lines())


@pytest.mark.parametrize("change, word", [
    ({"PROJECT_ID": "Acme"}, "PROJECT_ID"), ({"HOSTNAME": "https://x.example.com"}, "HOSTNAME"), ({"BUDGET": "1000"}, "BUDGET"),
    ({"PROVIDER": "claude_code"}, "PROVIDER"), ({"ZONE": "mumbai"}, "ZONE"), ({"HOSTNAME": ""}, "HOSTNAME is empty"), ({"API_KEY": "x"}, "not a setting"),
    ({"ALLOWED_EMAILS": ""}, "ALLOWED_EMAILS"), ({"GOOGLE_CLIENT_ID": "GOCSPX-oops"}, "GOOGLE_CLIENT_ID"), ({"SIGN_IN": "none"}, "SIGN_IN"), ({"READING": "fast"}, "READING"),
])
def test_wrong_settings_are_named(kit, change, word):
    kit.settings(**change)
    r = kit.run("plan")
    assert r.returncode == 1 and word in r.stderr


def test_settings_are_read_and_never_run(kit, tmp_path):
    kit.settings(COMPANY=f"$(touch {tmp_path}/ran) `touch {tmp_path}/ran`")
    assert kit.run("plan").returncode == 0
    assert not (tmp_path / "ran").exists()


def test_with_vertex_no_api_key_is_asked_for(kit):
    kit.settings(PROVIDER="vertex")
    assert "intakeflow-anthropic-key" not in (r := kit.run("up")).stdout and r.returncode == 3
    assert kit.run("secrets", typed=f"{TUNNEL}\n{GOOGLE}\n").returncode == 0
    assert kit.run("up").returncode == 0
    assert "GOOGLE_CLOUD_PROJECT=acme-intake-1" in (kit.fake / "app.env").read_text()
    assert any("roles/aiplatform.user" in ln for ln in kit.lines())


def test_a_wrong_key_is_refused_and_enter_keeps_the_old_one(kit):
    kit.run("up")
    assert "should start with" in kit.run("secrets", typed="hello\n").stderr
    assert kit.run("secrets", typed="\n\n\n").stdout.count("unchanged") == 3


def test_update_and_the_way_back(kit):
    kit.install()
    tag = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=kit.repo, capture_output=True, text=True, check=True).stdout.strip()
    (kit.repo / "new.txt").write_text("x")
    subprocess.run(["git", "add", "new.txt"], cwd=kit.repo, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "y"], cwd=kit.repo, check=True)
    kit.calls()
    assert kit.run("update").returncode == 0
    lines = kit.lines()
    assert any("builds submit" in ln for ln in lines) and any("systemctl restart" in ln for ln in lines)
    back = kit.run("update", tag)
    assert back.returncode == 0 and f"Running {tag}" in back.stdout
    assert any(f"app-image=us-central1-docker.pkg.dev/acme-intake-1/intakeflow/intakeflow:{tag}" in ln for ln in kit.lines())
    assert "there is no image nope" in kit.run("update", "nope").stderr


def test_remove_asks_for_the_name(kit):
    kit.install()
    assert kit.run("remove", typed="yes\n").returncode == 1
    assert not any("projects delete" in ln for ln in kit.lines())
    assert kit.run("remove", typed="acme-intake-1\n").returncode == 0


def test_a_configuration_travels_both_ways(kit):
    kit.install()
    assert kit.run("config-get").returncode == 0
    assert (kit.dir / "config.yaml").read_text() == "from the machine\n"
    assert "already" in kit.run("config-get").stderr
    kit.calls()
    assert kit.run("config-put").returncode == 0
    assert any(c["stdin"] == "from the machine\n" for c in kit.calls())


def test_the_selftest_leaves_the_real_site_alone(kit):
    kit.install()
    kit.calls()
    r = kit.run("selftest")
    assert r.returncode == 0 and "from the machine" in r.stdout
    assert sum(c["args"][:2] == ["compute", "ssh"] for c in kit.calls()) == 1
    text = (KIT / "selftest.sh").read_text()
    assert "/mnt/disks" not in text and " -p " not in text and "docker rm -f intakeflow " not in text


def test_a_tab_is_added_with_its_name_kept_whole(kit):
    kit.install()
    kit.calls()
    name = "O'Neil & Sons $(id)"
    assert kit.run("tab", name, "bill_of_lading").returncode == 0
    sent = next(str(a) for c in kit.calls() for a in [*c["args"], c["stdin"]] if "intakeflow tab" in str(a))
    words = subprocess.run(["bash", "-c", f'sudo() {{ printf "%s\\n" "$@"; }}; {sent.removeprefix("--command=")}'], check=True, capture_output=True, text=True).stdout.splitlines()
    assert words[-6:] == ["tab", name, "-c", "/tenant/config.yaml", "--template", "bill_of_lading"]
    assert kit.run("tab").returncode != 0 and kit.run("tab", "X", "a; id").returncode != 0
    assert not any("intakeflow tab" in ln for ln in kit.lines())


# ---------------------------------------------------------------- the machine itself


class Machine:
    def __init__(self, tmp: Path, provider: str = "anthropic"):
        self.tmp, self.log = tmp, tmp / "log"
        self.secrets = {"intakeflow-anthropic-key": KEY, "intakeflow-tunnel-token": TUNNEL, "intakeflow-admin-password": "a-long-password", "intakeflow-google-secret": GOOGLE}
        at = "/computeMetadata/v1/"
        self.meta = {
            at + "project/project-id": "acme-intake-1", at + "instance/service-accounts/default/token": '{"access_token":"tok","expires_in":3599}',
            at + "instance/attributes/app-image": "us-central1-docker.pkg.dev/acme-intake-1/intakeflow/intakeflow:abc",
            at + "instance/attributes/app-env": f"INTAKEFLOW_COMPANY=Acme & Sons\nINTAKEFLOW_PROVIDER={provider}",
        }
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = outer.meta.get(self.path) if self.headers.get("Metadata-Flavor") == "Google" else None
                if "/secrets/" in self.path and self.headers.get("Authorization") == "Bearer tok":
                    value = outer.secrets.get(self.path.split("/")[4])
                    body = value and json.dumps({"payload": {"data": base64.b64encode(value.encode()).decode(), "dataCrc32c": "1"}}, indent=2)
                self.send_response(200 if body else 404)
                self.end_headers()
                self.wfile.write((body or "").encode())

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{self.server.server_port}"
        bin_ = tmp / "bin"
        bin_.mkdir()
        self.bin = bin_
        note = f'#!/bin/sh\necho "$(basename "$0") $*" >> "{self.log}"\n'
        for name in ("mount", "mkfs.ext4", "fsck.ext4", "chown"):
            script(bin_ / name, note)
        script(bin_ / "mountpoint", "#!/bin/sh\nexit 1\n")
        script(bin_ / "blkid", note + "exit ${BLKID:-0}\n")
        script(bin_ / "docker", note + f'case "$1 $2" in "image inspect") exit 1;; "login "*) cat >> "{self.log}";; esac\n'
                                       f'case "$*" in *" init "*) echo new > "{tmp}/mnt/tenant/config.yaml";; *" check "*) exit ${{CHECK:-0}};; esac\n')
        (tmp / "disk").touch()
        self.env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "METADATA": url + "/computeMetadata/v1", "SECRETS": url,
                    "RUN": str(tmp / "run"), "DISK": str(tmp / "disk"), "MOUNT": str(tmp / "mnt"), "no_proxy": "127.0.0.1"}

    def run(self, *args: str, typed: str = "", **env: str) -> tuple[subprocess.CompletedProcess, str]:
        self.log.write_text("")
        r = subprocess.run(["bash", str(KIT / "host.sh"), *args], check=False, input=typed, capture_output=True, text=True, env={**self.env, **env}, timeout=60)
        return r, self.log.read_text()


@pytest.fixture()
def machine(tmp_path):
    m = Machine(tmp_path)
    yield m
    m.server.shutdown()


def test_first_start_formats_an_empty_disk_only(machine):
    r, log = machine.run("prepare", BLKID="2")
    assert r.returncode == 0, r.stderr
    assert "mkfs.ext4" in log and "init /tenant --template starter" in log
    assert (machine.tmp / "run" / "app.env").read_text().splitlines() == [
        "INTAKEFLOW_COMPANY=Acme & Sons", "INTAKEFLOW_PROVIDER=anthropic", f"ANTHROPIC_API_KEY={KEY}", "INTAKEFLOW_ADMIN_PASSWORD=a-long-password"]
    assert (machine.tmp / "run" / "app.env").stat().st_mode & 0o777 == 0o600
    assert KEY not in log

    r, log = machine.run("prepare", BLKID="0")
    assert r.returncode == 0 and "mkfs.ext4" not in log and " init " not in log

    r, log = machine.run("prepare", BLKID="8")
    assert r.returncode == 1 and "mkfs.ext4" not in log

    (machine.tmp / "disk").unlink()
    r, log = machine.run("prepare", BLKID="2")
    assert r.returncode == 1 and "mkfs.ext4" not in log


def test_with_google_the_machine_gets_no_password(machine):
    machine.meta["/computeMetadata/v1/instance/attributes/app-env"] += "\nINTAKEFLOW_PASSWORD_LOGIN=false"
    r, _ = machine.run("prepare")
    env = (machine.tmp / "run" / "app.env").read_text()
    assert r.returncode == 0 and f"INTAKEFLOW_GOOGLE_CLIENT_SECRET={GOOGLE}" in env and "ADMIN_PASSWORD" not in env


def test_without_a_key_nothing_starts(machine):
    del machine.secrets["intakeflow-anthropic-key"]
    r, _ = machine.run("prepare")
    assert r.returncode == 1 and "run ./hosting.sh secrets" in r.stderr
    assert not (machine.tmp / "run" / "app.env").exists()


def test_the_containers_have_no_rights_and_no_open_port(machine):
    machine.run("prepare")
    _, app = machine.run("app")
    r, tunnel = machine.run("tunnel")
    assert r.returncode == 0, r.stderr
    for log in (app, tunnel):
        run = next(ln for ln in log.splitlines() if ln.startswith("docker run"))
        assert "--read-only" in run and "--cap-drop ALL" in run and "--memory " in run
        assert " -p " not in run and "--publish" not in run and "--network host" not in run
        assert KEY not in log and TUNNEL not in log
    assert (machine.tmp / "run" / "tunnel.env").read_text() == f"TUNNEL_TOKEN={TUNNEL}\n"


def test_the_free_address_finds_the_app_by_its_name(machine):
    machine.run("prepare")
    _, app = machine.run("app")
    name = re.search(r"--hostname (\S+)", (KIT / "README.md").read_text())[1]
    assert f"--network-alias {name} " in app and "--network-alias app " in app


def test_a_wrong_configuration_is_not_taken_over(machine):
    machine.run("prepare")
    config = machine.tmp / "mnt" / "tenant" / "config.yaml"
    r, _ = machine.run("check", typed="broken", CHECK="1")
    assert r.returncode == 1 and config.read_text() == "new\n" and not config.with_name("config.new.yaml").exists()
    r, _ = machine.run("check", typed="better")
    assert r.returncode == 0 and config.read_text() == "better" and config.with_name("config.before.yaml").read_text() == "new\n"


def test_the_starter_setup_with_and_without_google(tmp_path, monkeypatch):
    path = ROOT / "src" / "intakeflow" / "templates" / "starter" / "config.yaml"
    for k in [k for k in os.environ if k.startswith("INTAKEFLOW_")]:
        monkeypatch.delenv(k)
    assert load_config(path).auth.oidc is None
    for k, v in {"GOOGLE_CLIENT_ID": "x", "GOOGLE_CLIENT_SECRET": "y", "ALLOWED_EMAILS": "me@example.com", "ADMIN_EMAIL": "me@example.com",
                 "PASSWORD_LOGIN": "false", "PUBLIC_URL": "https://intake.example.com", "READING": "economy"}.items():
        monkeypatch.setenv(f"INTAKEFLOW_{k}", v)
    c = load_config(path)
    assert c.auth.oidc.allowed_emails == ["me@example.com"] and not c.auth.password_login and c.agents.reading == "economy"


def test_what_the_machine_is_told_at_start():
    text = (KIT / "cloud-init.yaml").read_text()
    data = yaml.safe_load(text)
    assert text.startswith("#cloud-config\n")
    units = {Path(f["path"]).name: f["content"] for f in data["write_files"]}
    assert set(units) == {"fetch", "intakeflow.service", "intakeflow-tunnel.service", "intakeflow-reboot.service", "intakeflow-reboot.timer"}
    for started in ("intakeflow.service", "intakeflow-tunnel.service", "intakeflow-reboot.timer"):
        assert any(started in c for c in data["runcmd"])
