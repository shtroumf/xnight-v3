#!/usr/bin/env python3
"""Installe / met a jour les skills UI/UX Pro Max dans .opencode/skills.

Replique ce que fait le CLI officiel `uipro init --ai opencode` (paquet npm
ui-ux-pro-max-cli) sans avoir besoin de Node.js : telecharge l'archive du
depot GitHub, copie les donnees et scripts de l'orchestrateur, genere son
SKILL.md depuis le template `opencode` et copie les 6 sous-skills.

Usage :
  python scripts/update_ui_ux_pro_max.py
  python scripts/update_ui_ux_pro_max.py --ref main --dest .opencode/skills
  python scripts/update_ui_ux_pro_max.py --dry-run

Ne touche qu'aux dossiers des skills UI/UX Pro Max (ui-ux-pro-max,
banner-design, brand, design, design-system, slides, ui-styling) : les autres
skills presents dans .opencode/skills sont conserves.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

REPO = "nextlevelbuilder/ui-ux-pro-max-skill"
ORCHESTRATOR = "ui-ux-pro-max"


def apply_quick_reference(content: str, include: bool) -> str:
    """Resout les blocs {{#QR}}...{{/QR}} / {{#NOQR}}...{{/NOQR}}."""
    if include:
        drop = re.compile(r"\{\{#NOQR\}\}[\s\S]*?\{\{\/NOQR\}\}")
        keep = re.compile(r"\{\{#QR\}\}([\s\S]*?)\{\{\/QR\}\}")
    else:
        drop = re.compile(r"\{\{#QR\}\}[\s\S]*?\{\{\/QR\}\}")
        keep = re.compile(r"\{\{#NOQR\}\}([\s\S]*?)\{\{\/NOQR\}\}")
    return drop.sub("", keep.sub(lambda m: m.group(1), content))


def render_frontmatter(frontmatter: dict[str, str]) -> str:
    lines = ["---"]
    for key, value in frontmatter.items():
        if any(ch in value for ch in ':"\n'):
            value = value.replace('"', '\\"')
            lines.append(f'{key}: "{value}"')
        else:
            lines.append(f"{key}: {value}")
    lines += ["---", ""]
    return "\n".join(lines)


def render_skill(skill_root: Path, assets: Path) -> str:
    platform = json.loads(
        (assets / "templates" / "platforms" / "opencode.json").read_text(encoding="utf-8")
    )
    include_qr = bool(platform.get("sections", {}).get("quickReference"))
    content = apply_quick_reference(
        (assets / "templates" / "base" / "skill-content.md").read_text(encoding="utf-8"),
        include_qr,
    )
    qr = ""
    if include_qr:
        qr = (assets / "templates" / "base" / "quick-reference.md").read_text(encoding="utf-8")

    script_path = f"{skill_root}/{platform['scriptPath']}".replace("//", "/")
    content = (
        content.replace("{{TITLE}}", platform["title"])
        .replace("{{DESCRIPTION}}", platform["description"])
        .replace("{{SCRIPT_PATH}}", script_path)
        .replace("{{SKILL_OR_WORKFLOW}}", platform["skillOrWorkflow"])
        .replace("{{QUICK_REFERENCE}}", ("\n" + qr) if qr else "")
    )
    return render_frontmatter(platform["frontmatter"]) + content


def download_repo(ref: str) -> Path:
    url = f"https://codeload.github.com/{REPO}/zip/refs/heads/{ref}"
    print(f"Telechargement de {url} ...")
    payload = urllib.request.urlopen(url, timeout=180).read()
    tmp = Path(tempfile.mkdtemp(prefix="uipro-"))
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        archive.extractall(tmp)
    roots = [p for p in tmp.iterdir() if p.is_dir()]
    if not roots:
        raise RuntimeError("archive GitHub inattendue (dossier racine absent)")
    return roots[0]


def install(repo_root: Path, dest: Path, dry_run: bool) -> list[str]:
    assets = repo_root / "cli" / "assets"
    sub_skills = sorted(
        p.name for p in (assets / "skills").iterdir() if p.is_dir()
    )
    targets = [ORCHESTRATOR, *sub_skills]
    skill_root = dest.resolve().as_posix()
    try:
        skill_root = Path(skill_root).relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        pass

    for name in targets:
        print(f"{'[dry-run] ' if dry_run else ''}ecriture : {dest / name}")
    if dry_run:
        return targets

    dest.mkdir(parents=True, exist_ok=True)
    orchestrator_dir = dest / ORCHESTRATOR
    if orchestrator_dir.exists():
        shutil.rmtree(orchestrator_dir)
    orchestrator_dir.mkdir(parents=True)
    for sub in ("data", "scripts"):
        shutil.copytree(assets / sub, orchestrator_dir / sub)
    skill_md = render_skill(skill_root, assets)
    (orchestrator_dir / "SKILL.md").write_text(skill_md, encoding="utf-8", newline="\n")

    for name in sub_skills:
        target = dest / name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(assets / "skills" / name, target)
    return targets


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ref", default="main", help="branche ou tag GitHub (defaut : main)")
    parser.add_argument(
        "--dest",
        default=None,
        help="dossier de destination (defaut : <racine du depot>/.opencode/skills)",
    )
    parser.add_argument("--dry-run", action="store_true", help="affiche sans ecrire")
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parent.parent
    dest = Path(args.dest) if args.dest else project_root / ".opencode" / "skills"

    repo_root = download_repo(args.ref)
    try:
        targets = install(repo_root, dest, args.dry_run)
    finally:
        shutil.rmtree(repo_root.parent, ignore_errors=True)

    if not args.dry_run:
        print(f"OK : {len(targets)} skills UI/UX Pro Max installes dans {dest}")
        print("  " + ", ".join(targets))
    return 0


if __name__ == "__main__":
    sys.exit(main())
