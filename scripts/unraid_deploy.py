#!/usr/bin/env python3
"""Déploiement / exploitation du conteneur xnight-v3 sur l'Unraid via l'API Docker.

L'API Docker de l'Unraid est exposée sur http://192.168.0.2:2375 (LAN uniquement).
Ce script ne contient AUCUN secret : le conteneur est créé avec les variables
secrètes vides ; elles se saisissent ensuite dans Dynamix (template my-xnight-v3.xml)
puis « Apply » recrée le conteneur avec les secrets.

Commandes :
  python scripts/unraid_deploy.py status
  python scripts/unraid_deploy.py template-install   # copie le template sur la clé (via share flash)
  python scripts/unraid_deploy.py pull               # télécharge ghcr.io/shtroumf/xnight-v3:latest
  python scripts/unraid_deploy.py deploy             # crée (si absent) et démarre le conteneur
  python scripts/unraid_deploy.py restart            # redémarre (conserve la config/secrets Dynamix)
  python scripts/unraid_deploy.py logs --tail 80
  python scripts/unraid_deploy.py health             # teste /healthz sur http://192.168.0.2:8080

Variables : UNRAID_DOCKER_URL (défaut http://192.168.0.2:2375), XNIGHT_HOST_PORT (défaut 8080).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = os.getenv("UNRAID_DOCKER_URL", "http://192.168.0.2:2375").rstrip("/")
NAME = "xnight-v3"
IMAGE = "ghcr.io/shtroumf/xnight-v3:latest"
HOST_PORT = int(os.getenv("XNIGHT_HOST_PORT", "8080"))
TEMPLATE_FILE = Path(__file__).resolve().parent.parent / "unraid" / "xnight-v3.xml"
TEMPLATE_DIR = Path(r"\\192.168.0.2\flash\config\plugins\dockerMan\templates-user")
TEMPLATE_NAME = "my-xnight-v3.xml"

STATE_DIR = "/mnt/cache/Dockers/appdata/xnight-v3"
WORK_DIR = "/mnt/user/DATA/Videos/xnight-work"
DELME_DIR = "/mnt/user/DATA/Videos/delme"
MOVIES_DIR = "/mnt/user/DATA/Videos/Movies"
ANIME_DIR = "/mnt/user/DATA/Videos/Anime"

NON_SECRET_ENV = {
    "TZ": "America/Toronto",
    "MIN_FREE_GB": "20",
    "SUNDAY_START": "22:00",
    "SUNDAY_END": "00:55",
    "NIGHT_TIME": "01:00",
    "RANDOM_DELAY_MIN": "2",
    "RANDOM_DELAY_MAX": "15",
    "WEB_PORT": "8080",
    "PLEX_URL": "",
    # Secrets : vides à la création ; à saisir dans Dynamix.
    "TMDB_API_KEY": "",
    "PLEX_TOKEN": "",
    "PANEL_ACCOUNT_USER": "",
    "PANEL_ACCOUNT_PASS": "",
    "PANEL_STREAM_USER": "",
    "PANEL_STREAM_PASS": "",
}


def api(method: str, path: str, timeout: int = 60, data: bytes | None = None,
        headers: dict | None = None) -> bytes:
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:1000]
        raise SystemExit(f"{method} {path} -> HTTP {exc.code} : {body}") from exc


def find(name: str = NAME) -> dict | None:
    containers = json.loads(api("GET", "/containers/json?all=1"))
    for c in containers:
        if name in [n.lstrip("/") for n in c.get("Names", [])]:
            return c
    return None


def template_install() -> None:
    data = TEMPLATE_FILE.read_bytes()
    TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    (TEMPLATE_DIR / TEMPLATE_NAME).write_bytes(data)
    print(f"template écrit : {TEMPLATE_DIR / TEMPLATE_NAME}")


def pull(image: str = IMAGE, timeout: int = 1800) -> None:
    repo, tag = image.rsplit(":", 1)
    query = urllib.parse.urlencode({"fromImage": repo, "tag": tag})
    req = urllib.request.Request(f"{BASE}/images/create?{query}", method="POST")
    print(f"téléchargement de {image}…")
    last = ""
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                j = json.loads(line)
            except ValueError:
                continue
            if "error" in j:
                raise SystemExit("pull impossible : " + str(j["error"]))
            status = j.get("status", "")
            if status and status != last and any(
                k in status for k in ("Pull complete", "Downloaded", "Already exists", "Pulling from", "Downloading")
            ):
                if "Downloading" in status or "Pulling from" in status or "Already exists" in status:
                    print("  ", status)
                last = status
    print("image téléchargée")


def build_body() -> dict:
    return {
        "Image": IMAGE,
        "Env": [f"{k}={v}" for k, v in NON_SECRET_ENV.items()],
        "Labels": {
            "net.unraid.docker.managed": "dockerman",
            "net.unraid.docker.webui": "http://[IP]:[PORT:8080]/",
            "org.opencontainers.image.title": "xnight-v3",
            "org.opencontainers.image.description": "Dashboard local et chaîne nocturne : acquisition IPTV française et reprise Plex",
            "org.opencontainers.image.url": "https://github.com/shtroumf/xnight-v3",
        },
        "ExposedPorts": {"8080/tcp": {}},
        "HostConfig": {
            "RestartPolicy": {"Name": "unless-stopped"},
            "NetworkMode": "bridge",
            "Binds": [
                f"{STATE_DIR}:/data",
                f"{WORK_DIR}:/work",
                f"{DELME_DIR}:/delme",
                f"{MOVIES_DIR}:/media/movies",
                f"{ANIME_DIR}:/media/anime",
            ],
            "PortBindings": {"8080/tcp": [{"HostIp": "", "HostPort": str(HOST_PORT)}]},
        },
    }


def deploy() -> None:
    if find():
        print("conteneur déjà présent : utiliser restart / logs (ou le recréer depuis Dynamix)")
        return
    body = json.dumps(build_body()).encode("utf-8")
    res = json.loads(api("POST", f"/containers/create?name={NAME}", data=body,
                         headers={"Content-Type": "application/json"}, timeout=60))
    cid = res["Id"]
    api("POST", f"/containers/{cid}/start", timeout=60)
    print(f"conteneur {NAME} créé et démarré (id {cid[:12]}), port hôte {HOST_PORT}")


def restart() -> None:
    c = find()
    if not c:
        raise SystemExit("conteneur absent")
    api("POST", f"/containers/{c['Id']}/restart?t=10", timeout=60)
    print("conteneur redémarré")


def demux(data: bytes) -> str:
    out = []
    i = 0
    while i + 8 <= len(data):
        size = int.from_bytes(data[i + 4:i + 8], "big")
        out.append(data[i + 8:i + 8 + size].decode("utf-8", errors="replace"))
        i += 8 + size
    return "".join(out) if out else data.decode("utf-8", errors="replace")


def logs(tail: int = 80) -> None:
    c = find()
    if not c:
        raise SystemExit("conteneur absent")
    raw = api("GET", f"/containers/{c['Id']}/logs?stdout=1&stderr=1&tail={tail}&timestamps=1", timeout=30)
    print(demux(raw))


def status() -> None:
    c = find()
    if not c:
        print("conteneur absent")
        return
    d = json.loads(api("GET", f"/containers/{c['Id']}/json"))
    print("id      :", c["Id"][:12])
    print("état    :", d["State"]["Status"], "| startedAt", d["State"].get("StartedAt"))
    print("image   :", d["Config"]["Image"])
    print("ports   :", d["HostConfig"].get("PortBindings"))
    print("montages:", [f"{m['Source']} -> {m['Destination']}" for m in d.get("Mounts", [])])
    secret_markers = ("PASS=", "TOKEN=", "API_KEY=", "USER=")
    for e in sorted(d["Config"].get("Env") or []):
        k = e.split("=", 1)[0]
        print(f"  {k}=" + ("***" if any(k.endswith(m.rstrip("=")) for m in secret_markers) else e.split("=", 1)[1]))


def health() -> None:
    for path in ("/healthz", "/api/state"):
        with urllib.request.urlopen(f"http://192.168.0.2:{HOST_PORT}{path}", timeout=10) as r:
            print(path, "->", r.status, r.read().decode("utf-8")[:300])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("template-install")
    sub.add_parser("pull")
    sub.add_parser("deploy")
    sub.add_parser("restart")
    sub.add_parser("health")
    lg = sub.add_parser("logs")
    lg.add_argument("--tail", type=int, default=80)
    args = ap.parse_args(argv)
    if args.cmd == "status":
        status()
    elif args.cmd == "template-install":
        template_install()
    elif args.cmd == "pull":
        pull()
    elif args.cmd == "deploy":
        deploy()
    elif args.cmd == "restart":
        restart()
    elif args.cmd == "health":
        health()
    elif args.cmd == "logs":
        logs(args.tail)
    return 0


if __name__ == "__main__":
    sys.exit(main())
