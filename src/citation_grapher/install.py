"""Copy the skill to where an agent harness looks for skills."""

from __future__ import annotations

import os
import shutil
from importlib import resources
from pathlib import Path

from . import __version__


SKILL = "citation-grapher"
MARKER = ".installed-by-citation-grapher"
# The skill text is the same everywhere; only the folder differs.
PLATFORMS = {
    "claude": (".claude", "CLAUDE_CONFIG_DIR"),
    "codex": (".codex", "CODEX_HOME"),
    "agents": (".agents", None),
}


class InstallError(Exception):
    pass


def skill_dir(platform: str, project: bool) -> Path:
    folder, variable = PLATFORMS[platform]
    if project:
        root = Path.cwd() / folder
    elif variable and os.environ.get(variable):
        root = Path(os.environ[variable])
    else:
        root = Path.home() / folder
    return root / "skills" / SKILL


def _check_ours(target: Path) -> None:
    if target.is_symlink() or (target.exists() and not (target / MARKER).is_file()):
        raise InstallError(f"{target} was not created by this tool, so it is left alone. Move it away first.")


def install(platform: str, project: bool = False) -> Path:
    target = skill_dir(platform, project)
    _check_ours(target)
    source = resources.files(__package__).joinpath("skill")
    if target.exists():
        shutil.rmtree(target)
    (target / "references").mkdir(parents=True)
    (target / "SKILL.md").write_text(source.joinpath("SKILL.md").read_text(encoding="utf-8"), encoding="utf-8")
    for item in source.joinpath("references").iterdir():
        if item.name.endswith(".md"):
            (target / "references" / item.name).write_text(item.read_text(encoding="utf-8"), encoding="utf-8")
    (target / MARKER).write_text(__version__ + "\n", encoding="utf-8")
    return target


def uninstall(platform: str, project: bool = False) -> Path | None:
    target = skill_dir(platform, project)
    if not target.exists() and not target.is_symlink():
        return None
    _check_ours(target)
    shutil.rmtree(target)
    return target
