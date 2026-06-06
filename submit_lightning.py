#!/usr/bin/env python
"""Submit the needle finetune to Lightning AI.

Creates (or reuses) a GPU Studio, uploads the needle-format datasets + the remote
finetune script, runs it on the GPU, and downloads the resulting checkpoints.

Credentials are read from env vars or a local `lightning.env` file (KEY=VALUE lines):
    LIGHTNING_API_KEY   (required)
    LIGHTNING_USER_ID   (required)
    LIGHTNING_TEAMSPACE (required unless passed with --teamspace)
    LIGHTNING_ORG       (optional, if the teamspace is org-owned)

Run:  hackathon/bin/python submit_lightning.py --teamspace <name> --machine L4 --epochs 3
"""
import argparse
import os
import sys


def load_env_file(path: str) -> None:
    if not os.path.exists(path):
        return
    for line in open(path):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def resolve_teamspace(name=None):
    """Return a Teamspace object, auto-discovering the user's single teamspace if unnamed."""
    from lightning_sdk import Teamspace, User, Organization
    from lightning_sdk.api.user_api import UserApi
    api = UserApi()
    mships = api._get_all_teamspace_memberships(user_id="")
    if not mships:
        sys.exit("No teamspaces found for this account.")
    if name:
        match = [m for m in mships if getattr(m, "name", None) == name]
        if not match:
            avail = ", ".join(getattr(m, "name", "?") for m in mships)
            sys.exit(f"Teamspace '{name}' not found. Available: {avail}")
        m = match[0]
    elif len(mships) == 1:
        m = mships[0]
    else:
        avail = ", ".join(getattr(m, "name", "?") for m in mships)
        sys.exit(f"Multiple teamspaces; pass --teamspace. Available: {avail}")

    authed = api._client.auth_service_get_user()
    owner_id = getattr(m, "owner_id", None)
    # org-owned if the membership owner is not the authed user
    if owner_id and owner_id != authed.id:
        return Teamspace(name=m.name, org=Organization(name=getattr(m, "owner_name", None)))
    return Teamspace(name=m.name, user=User(name=authed.username))


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    load_env_file(os.path.join(here, ".env"))
    load_env_file(os.path.join(here, "lightning.env"))

    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="needle-finetune", help="Studio name")
    ap.add_argument("--teamspace", default=os.environ.get("LIGHTNING_TEAMSPACE"))
    ap.add_argument("--machine", default="L4", help="GPU machine, e.g. L4, A100, H100")
    ap.add_argument("--epochs", default="3")
    ap.add_argument("--datasets", nargs="+", default=["issues", "tasks"])
    ap.add_argument("--keep-running", action="store_true",
                    help="Do not stop the Studio after finishing")
    args = ap.parse_args()

    missing = [k for k in ("LIGHTNING_API_KEY", "LIGHTNING_USER_ID") if not os.environ.get(k)]
    if missing:
        sys.exit(f"Missing credentials: {', '.join(missing)} (set env or .env)")

    from lightning_sdk import Studio, Machine

    machine = Machine.from_str(args.machine) if hasattr(Machine, "from_str") else getattr(Machine, args.machine)

    teamspace = resolve_teamspace(args.teamspace)
    print(f"→ Teamspace: {teamspace.name}")
    print(f"→ Connecting to Studio '{args.name}' ...")
    studio = Studio(name=args.name, teamspace=teamspace, create_ok=True)

    print(f"→ Starting Studio on {args.machine} ...")
    studio.start(machine=machine)

    try:
        print("→ Uploading datasets + remote script ...")
        studio.upload_folder("needle_data", "needle_data")
        studio.upload_file("remote_finetune.sh", "remote_finetune.sh")
        studio.upload_file("eval_holdout.py", "eval_holdout.py")

        ds = " ".join(args.datasets)
        # Launch detached so a long run isn't bounded by a single HTTP command timeout.
        launch = (
            "rm -f finetune.status finetune.log; chmod +x remote_finetune.sh; "
            f"nohup env EPOCHS={args.epochs} bash remote_finetune.sh {ds} "
            "> finetune.log 2>&1 & echo LAUNCHED_$!"
        )
        print(f"→ Launching detached on Lightning {args.machine}: {ds}")
        print(studio.run(launch))

        # Poll until the status sentinel says OK / FAILED.
        import time
        last = ""
        for _ in range(240):  # up to ~2h at 30s
            time.sleep(30)
            status = studio.run("cat finetune.status 2>/dev/null || echo PENDING").strip()
            tail = studio.run("tail -n 4 finetune.log 2>/dev/null || true")
            if tail and tail != last:
                print(f"[{status}] " + tail.replace("\n", "\n        "))
                last = tail
            else:
                print(f"  … {status}")
            if status.startswith("OK") or status.startswith("FAILED"):
                break

        final = studio.run("cat finetune.status 2>/dev/null || echo UNKNOWN").strip()
        print("-" * 60, f"\nfinal status: {final}")
        if not final.startswith("OK"):
            print("⚠ Finetune did not report success — full log:")
            print(studio.run("cat finetune.log 2>/dev/null | tail -n 60"))

        print("→ Downloading checkpoints → ./lightning_ckpts ...")
        studio.download_folder("ckpts", "lightning_ckpts")
        try:
            studio.download_file("finetune.log", "lightning_ckpts/finetune.log")
        except Exception:
            pass
        print("✓ Checkpoints in ./lightning_ckpts/")
    finally:
        if not args.keep_running:
            print("→ Stopping Studio.")
            studio.stop()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
