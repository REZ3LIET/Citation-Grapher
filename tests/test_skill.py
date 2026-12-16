import json
import re
import shlex
from importlib import resources
from pathlib import Path

import pytest

from citation_grapher.cli import build_parser, main


SKILL = resources.files("citation_grapher").joinpath("skill")
TEXTS = {"SKILL.md": SKILL.joinpath("SKILL.md").read_text(encoding="utf-8"),
         **{item.name: item.read_text(encoding="utf-8") for item in SKILL.joinpath("references").iterdir()}}


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    (tmp_path / "project").mkdir()
    monkeypatch.chdir(tmp_path / "project")
    return tmp_path / "home"


def call(capsys, *argv):
    code = main([*argv])
    return code, json.loads(capsys.readouterr().out)


ROOT = Path(__file__).parent.parent
GUIDES = {name: (ROOT / name).read_text(encoding="utf-8") for name in ("README.md", "CONTRIBUTING.md")}


def commands(texts):
    for text in texts.values():
        blocks = re.findall(r"```bash\n(.*?)```", text, re.S)
        for line in "\n".join(blocks).splitlines():
            if line.startswith("citation-grapher "):
                yield pytest.param(line, id=line[:60])


@pytest.mark.parametrize("line", commands(TEXTS))
def test_every_documented_command_is_accepted_by_the_cli(line):
    args = build_parser().parse_args(shlex.split(line)[1:])
    assert args.json


@pytest.mark.parametrize("line", commands(GUIDES))
def test_every_command_in_the_readme_is_accepted_by_the_cli(line):
    build_parser().parse_args(shlex.split(line)[1:])


def test_links_and_images_in_the_guides_exist():
    for name, text in GUIDES.items():
        targets = re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'(?:src|srcset)="([^"]+)"', text)
        headings = {re.sub(r"[^\w -]", "", title).strip().lower().replace(" ", "-")
                    for title in re.findall(r"^#+ (.+)$", text, re.M)}
        for target in targets:
            if target.startswith("#"):
                assert target[1:] in headings, f"{name}: {target}"
            elif not target.startswith("https://"):
                assert (ROOT / target).is_file(), f"{name}: {target}"


def test_every_option_and_file_named_in_the_skill_exists():
    parser = build_parser()
    options = {option for sub in parser._subparsers._group_actions[0].choices.values()
               for action in sub._actions for option in action.option_strings}
    for name, text in TEXTS.items():
        assert set(re.findall(r"(?<![\w-])--[a-z][a-z-]+", text)) <= options, name
    assert set(re.findall(r"references/([\w-]+\.md)", TEXTS["SKILL.md"])) == set(TEXTS) - {"SKILL.md"}


def test_frontmatter_is_portable():
    frontmatter = TEXTS["SKILL.md"].split("---")[1]
    assert re.findall(r"^(\w[\w-]*):", frontmatter, re.M) == ["name", "description"]
    assert "name: citation-grapher\n" in frontmatter
    assert len(re.search(r'description: "(.*)"', frontmatter).group(1)) <= 1024
    assert len(TEXTS["SKILL.md"].splitlines()) < 200


@pytest.mark.parametrize("platform,folder", [("claude", ".claude"), ("codex", ".codex"), ("agents", ".agents")])
def test_install_update_and_uninstall(capsys, home, platform, folder):
    target = home / folder / "skills" / "citation-grapher"
    assert call(capsys, "install", "--json", "--platform", platform) == (0, {"installed": [str(target)]})
    assert (target / "SKILL.md").read_text() == TEXTS["SKILL.md"]
    assert {item.name for item in (target / "references").iterdir()} == set(TEXTS) - {"SKILL.md"}
    (target / "references" / "old.md").write_text("from an earlier version")
    call(capsys, "install", "--json", "--platform", platform)
    assert not (target / "references" / "old.md").exists()
    assert call(capsys, "uninstall", "--json", "--platform", platform) == (0, {"removed": [str(target)]})
    assert not target.exists() and target.parent.is_dir()
    assert call(capsys, "uninstall", "--json", "--platform", platform) == (0, {"removed": []})


def test_project_install_and_config_dir(capsys, home, monkeypatch, tmp_path):
    call(capsys, "install", "--json", "--project")
    assert (tmp_path / "project/.claude/skills/citation-grapher/SKILL.md").is_file()
    assert not home.exists()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "custom"))
    call(capsys, "install", "--json")
    assert (tmp_path / "custom/skills/citation-grapher/SKILL.md").is_file()


def test_a_skill_from_someone_else_is_never_touched(capsys, home):
    target = home / ".claude/skills/citation-grapher"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("mine")
    for command in ("install", "uninstall"):
        code, error = call(capsys, command, "--json")
        assert code == 2 and "left alone" in error["error"]
    assert (target / "SKILL.md").read_text() == "mine"
