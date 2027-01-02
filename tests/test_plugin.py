"""The agent plugin the package carries (DEC-14): one `corral` plugin, in a
marketplace of its own, for Claude Code and Codex alike. Its version moves with
the package's, so release-please must bump every manifest that carries one
(DEC-13)."""

import json
import re
from pathlib import Path

import corral
from corral import plugin

REPO = Path(__file__).resolve().parent.parent
MANIFEST_DIRS = (".claude-plugin", ".codex-plugin", ".antigravity-plugin")
MAX_SKILL_BODY_BYTES = 24_000  # Antigravity CLI truncates SKILL.md bodies above this (DEC-14)
MD_LINK = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]+)?\)")


def manifests() -> list[Path]:
    return sorted(p for d in MANIFEST_DIRS for p in (plugin.SHIPPED / d).glob("*.json"))


def versions(path: Path) -> dict[str, str]:
    """The version fields a manifest carries, by release-please jsonpath."""
    data = json.loads(path.read_text())
    found = {}
    if "version" in data:
        found["$.version"] = data["version"]
    if "version" in data.get("metadata", {}):
        found["$.metadata.version"] = data["metadata"]["version"]
    for i, entry in enumerate(data.get("plugins", [])):
        if "version" in entry:
            found[f"$.plugins[{i}].version"] = entry["version"]
    return found


def bumped() -> set[tuple[str, str]]:
    cfg = json.loads((REPO / "release-please-config.json").read_text())
    extra = cfg["packages"]["."]["extra-files"]
    return {(e["path"], e.get("jsonpath", "")) for e in extra if isinstance(e, dict)}


def test_every_manifest_version_is_the_packages_and_release_please_bumps_it():
    found = {
        (str(p.relative_to(REPO)), jsonpath): v
        for p in manifests()
        for jsonpath, v in versions(p).items()
    }
    assert ("src/corral/agent-plugin/.claude-plugin/plugin.json", "$.version") in found
    assert ("src/corral/agent-plugin/.antigravity-plugin/plugin.json", "$.version") in found
    for (path, jsonpath), v in found.items():
        assert v == corral.__version__, f"{path} {jsonpath} is {v}"
        assert (path, jsonpath) in bumped(), f"{path} {jsonpath} is not in extra-files"


def test_the_marketplace_lists_the_one_plugin_at_the_root():
    market = json.loads((plugin.SHIPPED / ".claude-plugin/marketplace.json").read_text())
    assert [p["name"] for p in market["plugins"]] == ["corral"]
    assert market["plugins"][0]["source"] == "./"  # skills/ is discovered from there


def test_the_repo_itself_is_no_marketplace():
    assert not [d for d in (*MANIFEST_DIRS, ".agents/plugins") if (REPO / d).exists()]


def frontmatter(skill: str) -> dict[str, str]:
    text = (plugin.SHIPPED / "skills" / skill / "SKILL.md").read_text()
    head = text.split("---\n")[1]
    return dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)


def test_the_plugin_holds_every_corral_skill():
    skills = sorted(p.parent.name for p in (plugin.SHIPPED / "skills").glob("*/SKILL.md"))
    assert skills == ["corral", "orchestrator"]
    for name in skills:
        assert frontmatter(name)["name"] == name


def test_the_orchestrator_runs_only_when_the_user_invokes_it():
    # DEC-34: Claude Code reads the frontmatter, Codex its agents/openai.yaml.
    assert frontmatter("orchestrator")["disable-model-invocation"] == "true"
    policy = (plugin.SHIPPED / "skills/orchestrator/agents/openai.yaml").read_text()
    lines = [line.split("#")[0].rstrip() for line in policy.splitlines()]
    assert "policy:" in lines
    assert "  allow_implicit_invocation: false" in lines
    assert "disable-model-invocation" not in frontmatter("corral")


def skill_body(skill_path: Path) -> bytes:
    """The body of a `SKILL.md` file without its YAML frontmatter."""
    text = skill_path.read_text(encoding="utf-8")
    _, _, body = text.split("---", 2)
    return body.lstrip("\n").encode("utf-8")


def test_every_skill_body_fits_within_antigravitys_limit():
    # DEC-14: Antigravity CLI truncates SKILL.md bodies past 24,000 bytes.
    skills = sorted((plugin.SHIPPED / "skills").glob("*/SKILL.md"))
    assert skills
    for path in skills:
        size = len(skill_body(path))
        assert size <= MAX_SKILL_BODY_BYTES, f"{path.parent.name}/SKILL.md body is {size} bytes"


def test_every_skill_reference_is_linked_and_every_link_resolves():
    # DEC-14: reference files sit under references/ and are linked from SKILL.md.
    for skill_path in sorted((plugin.SHIPPED / "skills").glob("*/SKILL.md")):
        skill_dir = skill_path.parent
        text = skill_path.read_text(encoding="utf-8")
        links = [
            target
            for target in MD_LINK.findall(text)
            if not target.startswith(("http://", "https://", "mailto:"))
        ]
        resolved: set[Path] = set()
        for target in links:
            dest = (skill_dir / target).resolve()
            assert dest.is_file(), f"{skill_path} links to missing {target}"
            resolved.add(dest)
        refs = sorted((skill_dir / "references").glob("*.md"))
        assert refs, f"{skill_dir.name} has no references/"
        for ref in refs:
            assert ref.resolve() in resolved, f"{ref.name} is not linked from {skill_path}"
