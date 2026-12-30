"""A stand-in for gcloud: remembers what was made, and writes down every call and what came in on standard input."""

import json
import os
import sys
from pathlib import Path

home = Path(os.environ["FAKE_GCLOUD"])
state_file = home / "state.json"
state = json.loads(state_file.read_text()) if state_file.exists() else {"things": [], "label": None, "secrets": {}}
args = [a for a in sys.argv[1:] if a != "--quiet"]
if args[:1] == ["--project"]:
    args = args[2:]
piped = sys.stdin.read() if "--data-file=-" in args or (args[:2] == ["compute", "ssh"] and "check" in args[-1]) else ""
with (home / "calls.jsonl").open("a") as f:
    f.write(json.dumps({"args": args, "stdin": piped}) + "\n")


def flag(name: str) -> str:
    return args[args.index(name) + 1] if name in args else ""


def done(text: str = "") -> None:
    state_file.write_text(json.dumps(state))
    if text:
        print(text)
    sys.exit(0)


def missing() -> None:
    print(f"ERROR: (gcloud.{'.'.join(args[:2])}) NOT_FOUND: The resource was not found", file=sys.stderr)
    sys.exit(1)


words = [a for a in args if not a.startswith("--")]
line = " ".join(args)
if os.environ.get("FAKE_DENIED") and os.environ["FAKE_DENIED"] in line:
    print("ERROR: PERMISSION_DENIED: no", file=sys.stderr)
    sys.exit(1)
if words[:2] == ["projects", "describe"]:
    if state["label"] is None:
        missing()
    done("4711" if "projectNumber" in line else state["label"])
if words[:2] == ["projects", "create"]:
    state["label"] = flag("--labels").removeprefix("app=")
    state["things"].append("compute networks default")  # as Google does
    done()
if words[:2] == ["projects", "delete"]:
    state["label"] = None
    done()
if words[:2] == ["config", "get-value"]:
    done("me@example.com")
if words[:3] == ["secrets", "versions", "list"]:
    done("1" if words[3] in state["secrets"] else "")
if words[:3] == ["secrets", "versions", "add"]:
    state["secrets"][words[3]] = piped
    done()
if words[:3] == ["secrets", "versions", "access"]:
    done(state["secrets"][flag("--secret")])
if words[:3] == ["billing", "budgets", "list"]:
    done("billingAccounts/1/budgets/2" if "budget" in state["things"] else "")
if words[:3] == ["billing", "budgets", "create"]:
    state["things"].append("budget")
    done()
if words[:2] == ["builds", "submit"]:
    (home / "source.tar.gz").write_bytes(Path(words[2]).read_bytes())
    state["things"].append("artifacts docker images " + flag("--substitutions").removeprefix("_IMAGE="))
    done()
if words[:2] == ["compute", "ssh"]:
    done("from the machine")
for verb in ("describe", "create"):
    if verb in words:
        i = words.index(verb)
        name = words[i + 2] if words[i + 1] == "snapshot-schedule" else words[i + 1]
        thing = " ".join([*words[:i], name.split("@")[0]])
        if verb == "create":
            state["things"].append(thing)
            for f in args:
                if "app-env=" in f:
                    (home / "app.env").write_text(Path(f.split("app-env=")[1]).read_text())
            done()
        if thing not in state["things"]:
            missing()
        done("on" if "resourcePolicies" in line and "policies" in state["things"] else "" if "resourcePolicies" in line else name)
if words[:3] == ["compute", "firewall-rules", "list"]:
    done("default-allow-ssh\ndefault-allow-rdp")
if words[:3] == ["compute", "networks", "delete"]:
    state["things"].remove("compute networks " + words[3])
    done()
if "add-resource-policies" in words:
    state["things"].append("policies")
for f in args:
    if "app-env=" in f:
        (home / "app.env").write_text(Path(f.split("app-env=")[1]).read_text())
done()
