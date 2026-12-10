"""Run local Quantora services from the repository root."""

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps/web"
HOST = "127.0.0.1"


def live() -> int:
    """Serve one local web address with Fast Refresh and Python source reload."""
    node = shutil.which("node")
    next_cli = WEB / "node_modules/next/dist/bin/next"
    if not node or not next_cli.is_file():
        raise SystemExit("Install Node and run pnpm install --frozen-lockfile in apps/web.")
    for port in (3001, 8712):
        with socket.socket() as probe:
            if probe.connect_ex((HOST, port)) == 0:
                raise SystemExit(f"Stop the existing Quantora service on {HOST}:{port} before starting live mode.")
    api_env = os.environ.copy()
    api_env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(ROOT / "src"), api_env.get("PYTHONPATH"))))
    api_env.setdefault("ATOMIC_MARKET_PUBLICATION", "true")
    web_env = {**os.environ, "API_ORIGIN": f"http://{HOST}:8712", "NEXT_DIST_DIR": ".next-local-live"}
    # Next loads its own env files. Use the repository key only if the web
    # service has no override in the shell or its development configuration.
    web_settings = {}
    for filename in (".env", ".env.development", ".env.local", ".env.development.local"):
        web_settings.update(dotenv_values(WEB / filename))
    root_settings = dotenv_values(ROOT / ".env")
    for key in ("OPENAI_API_KEY", "OPENAI_CHAT_MODEL"):
        if key not in web_env and not web_settings.get(key) and root_settings.get(key):
            web_env[key] = root_settings[key]
    children = []
    process_group = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
        else {"start_new_session": True}
    )
    try:
        children.append(subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "stock_agents.api.main:app",
             "--host", HOST, "--port", "8712", "--reload", "--reload-dir", str(ROOT / "src")],
            cwd=ROOT, env=api_env, **process_group,
        ))
        children.append(subprocess.Popen(
            [node, str(next_cli), "dev", "-H", HOST, "-p", "3001"],
            cwd=WEB, env=web_env, **process_group,
        ))
        print(f"Quantora live development at http://{HOST}:3001. Press Ctrl+C to stop.", flush=True)
        while all(child.poll() is None for child in children):
            time.sleep(0.25)
        return next((child.returncode for child in children if child.returncode is not None), 1)
    finally:
        for child in children:
            if child.poll() is None:
                if os.name == "nt":
                    child.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    os.killpg(child.pid, signal.SIGTERM)
        for child in children:
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def object_store(args: argparse.Namespace) -> int:
    settings = {**dotenv_values(ROOT / ".env"), **os.environ}
    endpoint = urlsplit(settings.get("S3_ENDPOINT") or "")
    if endpoint.scheme != "http" or endpoint.hostname not in {"127.0.0.1", "localhost"}:
        raise SystemExit("Set S3_ENDPOINT to the local HTTP address for SeaweedFS.")
    env = os.environ.copy()
    for source, dest in (
        ("S3_ACCESS_KEY", "AWS_ACCESS_KEY_ID"), ("S3_SECRET_KEY", "AWS_SECRET_ACCESS_KEY"),
        ("S3_BUCKET", "S3_BUCKET"),
    ):
        value = settings.get(source)
        if not value:
            raise SystemExit(f"Set {source} in .env before starting the object store.")
        env[dest] = value
    executable = shutil.which(args.executable)
    if not executable:
        raise SystemExit("Install the SeaweedFS weed binary or pass its path with --executable.")
    directory = args.data_dir.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    return subprocess.call([
        executable, "mini", "-ip=127.0.0.1", "-ip.bind=127.0.0.1", "-master.telemetry=false",
        "-master.volumeSizeLimitMB=256", f"-s3.port={endpoint.port or 80}", f"-dir={directory}",
    ], env=env)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    services = parser.add_subparsers(dest="service", required=True)
    for name in ("prepare", "api", "worker", "scheduler", "web", "web-dev"):
        services.add_parser(name)
    services.add_parser("live", help="run the web and API together with source reload")
    store = services.add_parser("object-store", help="start a loopback SeaweedFS S3 endpoint")
    store.add_argument("--data-dir", type=Path, required=True, help="persistent SeaweedFS directory")
    store.add_argument("--executable", default="weed", help="SeaweedFS binary (default: weed on PATH)")
    args = parser.parse_args()
    if args.service == "object-store":
        return object_store(args)
    if args.service == "live":
        return live()
    if args.service in {"web", "web-dev"}:
        configured_web = os.environ.get("QUANTORA_WEB_DIR") or dotenv_values(ROOT / ".env").get("QUANTORA_WEB_DIR")
        web = (ROOT / configured_web).resolve() if configured_web else WEB
        node = shutil.which("node")
        next_cli = web / "node_modules/next/dist/bin/next"
        if not node or not next_cli.is_file():
            raise SystemExit("Install Node and run pnpm install --frozen-lockfile in apps/web.")
        mode = "start" if args.service == "web" else "dev"
        return subprocess.call([node, str(next_cli), mode, "-H", "127.0.0.1", "-p", "3001"], cwd=web)
    if args.service == "prepare":
        from stock_agents.cli import main as cli
        from stock_agents.storage.s3 import ensure_bucket

        cli(["init-db"])
        ensure_bucket()
        print("Artifact bucket ready")
        return 0
    commands = {
        "api": ["uvicorn", "stock_agents.api.main:app", "--host", "127.0.0.1", "--port", "8701"],
        "worker": ["stock_agents.jobs.worker"],
        "scheduler": ["scripts.schedule_daily"],
    }
    return subprocess.call([sys.executable, "-m", *commands[args.service]], cwd=ROOT)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
