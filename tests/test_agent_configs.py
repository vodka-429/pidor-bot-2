"""Tests for universal agent role/skill configuration across Antigravity, Claude Code, and Codex."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import sync_agents  # noqa: E402

try:
    import tomllib  # type: ignore[import-not-found]
except ImportError:  # Python 3.10 in CI
    tomllib = None

ALLOWED_ANTIGRAVITY_TOOLS = {
    "read_file",
    "edit_file",
    "write_file",
    "run_command",
    "send_message",
}


def _split_frontmatter(text: str) -> tuple[str, str]:
    assert text.startswith("---\n"), "Markdown file must start with YAML frontmatter"
    parts = text.split("\n---\n", 1)
    assert len(parts) == 2, "Missing closing frontmatter delimiter"
    return parts[0][4:], parts[1]


def test_repo_agent_configs_are_in_sync():
    issues = sync_agents.check_sync(REPO_ROOT)
    assert issues == [], "Agent configs out of sync:\n" + "\n".join(issues)


def test_antigravity_and_claude_frontmatter_and_tools():
    manifest = sync_agents.load_manifest(REPO_ROOT)
    for role in manifest["roles"]:
        name = role["name"]

        agy_path = REPO_ROOT / ".agents" / "agents" / f"{name}.md"
        agy_fm, agy_body = _split_frontmatter(agy_path.read_text(encoding="utf-8"))
        assert f"name: {name}" in agy_fm
        assert "description: " in agy_fm
        assert "subagent: true" in agy_fm
        assert agy_body.strip()

        for tool in role["antigravity"].get("tools", []):
            assert tool in ALLOWED_ANTIGRAVITY_TOOLS, f"Unexpected Antigravity tool: {tool}"

        claude_path = REPO_ROOT / ".claude" / "agents" / f"{name}.md"
        claude_fm, claude_body = _split_frontmatter(
            claude_path.read_text(encoding="utf-8")
        )
        assert f"name: {name}" in claude_fm
        assert "description: " in claude_fm
        assert claude_body.strip()


def test_codex_toml_files_valid():
    manifest = sync_agents.load_manifest(REPO_ROOT)
    config_path = REPO_ROOT / ".codex" / "config.toml"
    config_text = config_path.read_text(encoding="utf-8")
    assert "[agents]" in config_text
    if tomllib is not None:
        parsed_cfg = tomllib.loads(config_text)
        assert parsed_cfg["agents"]["max_threads"] >= 1
        assert parsed_cfg["agents"]["max_depth"] >= 1

    for role in manifest["roles"]:
        name = role["name"]
        toml_path = REPO_ROOT / ".codex" / "agents" / f"{name}.toml"
        text = toml_path.read_text(encoding="utf-8")
        assert f'name = "{name}"' in text
        assert "description = " in text
        assert "developer_instructions = " in text

        if tomllib is not None:
            parsed = tomllib.loads(text)
            assert parsed["name"] == name
            assert parsed["description"] == role["description"]
            assert parsed["sandbox_mode"] == role["codex"]["sandbox_mode"]
            assert parsed["developer_instructions"].strip()


def test_skills_shared_via_claude_symlinks_without_duplicate_command():
    for skill_name in ("feature", "review"):
        skill_file = REPO_ROOT / ".agents" / "skills" / skill_name / "SKILL.md"
        assert skill_file.is_file(), f"Missing skill: {skill_name}"
        fm, body = _split_frontmatter(skill_file.read_text(encoding="utf-8"))
        assert f"name: {skill_name}" in fm
        assert "description: " in fm
        assert body.strip()

        claude_link = REPO_ROOT / ".claude" / "skills" / skill_name
        assert claude_link.is_symlink(), f"Missing Claude symlink for {skill_name}"
        assert (claude_link / "SKILL.md").resolve() == skill_file.resolve()

    legacy_cmd = REPO_ROOT / ".claude" / "commands" / "feature.md"
    assert not legacy_cmd.exists(), "Legacy .claude/commands/feature.md duplicates /feature"


def test_environment_json_valid():
    env_path = REPO_ROOT / ".agents" / "environment.json"
    data = json.loads(env_path.read_text(encoding="utf-8"))
    assert isinstance(data.get("install"), str) and data["install"].strip()


def test_sync_detects_drift_and_cleans_stale_symlinks(tmp_path: Path):
    roles_dir = tmp_path / ".agents" / "roles"
    roles_dir.mkdir(parents=True)
    (roles_dir / "helper.md").write_text("Follow AGENTS.md.\n", encoding="utf-8")
    (roles_dir / "manifest.json").write_text(
        json.dumps(
            {
                "codex": {"max_threads": 4, "max_depth": 1},
                "roles": [
                    {
                        "name": "helper",
                        "prompt_file": "helper.md",
                        "description": 'Test "quoted": helper',
                        "claude": {"tools": ["Read"], "model": "sonnet"},
                        "antigravity": {
                            "tools": ["read_file", "send_message"],
                            "subagent": True,
                            "mainAgent": False,
                            "model": "inherit",
                            "commandExecutionPolicy": "sandbox",
                        },
                        "codex": {"sandbox_mode": "read-only"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    skill_dir = tmp_path / ".agents" / "skills" / "demo"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo skill\n---\nBody\n",
        encoding="utf-8",
    )

    # Create a stale symlink that sync should remove
    claude_skills = tmp_path / ".claude" / "skills"
    claude_skills.mkdir(parents=True)
    stale_link = claude_skills / "removed"
    stale_link.symlink_to("../../.agents/skills/removed")

    assert sync_agents.check_sync(tmp_path)
    sync_agents.sync(tmp_path)
    assert sync_agents.check_sync(tmp_path) == []
    assert not stale_link.exists() and not stale_link.is_symlink()
    assert os.readlink(claude_skills / "demo") == "../../.agents/skills/demo"

    # Mutate one generated file and verify drift detection catches it
    codex_agent = tmp_path / ".codex" / "agents" / "helper.toml"
    codex_agent.write_text("# drifted\n", encoding="utf-8")
    issues = sync_agents.check_sync(tmp_path)
    assert any("helper.toml" in issue for issue in issues)
    assert sync_agents.main(["--check", "--repo-root", str(tmp_path)]) == 1

    # Re-sync restores clean state
    assert sync_agents.main(["--repo-root", str(tmp_path)]) == 0
    assert sync_agents.main(["--check", "--repo-root", str(tmp_path)]) == 0
