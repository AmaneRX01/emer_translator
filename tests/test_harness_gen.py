import json
import shutil

from conftest import INSTALL, launch_process as launch
from harness_gen.generator import claude_path


def create(project, hid):
    code, out, err = project("harness", "create", "demo", "reading", "--id", hid)
    assert code == 0, err
    return project.root / "harnesses" / "demo" / "stage-2-reading" / f"harness-{hid}", out


def test_claude_settings_deny_siblings_and_tool(project):
    a, _ = create(project, "a")
    b, out = create(project, "b")
    assert out["refreshed"] == ["a"]
    deny = json.loads((a / ".claude" / "settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
    for path in (b, project.root / "projects", INSTALL / "cli", INSTALL / "prompts"):
        assert f"Read({claude_path(path)}/**)" in deny and f"Edit({claude_path(path)}/**)" in deny
    assert not any(claude_path(a) + "/" in rule for rule in deny)
    assert "Edit(./read.py)" in deny
    allow = json.loads((a / ".claude" / "settings.json").read_text(encoding="utf-8"))["permissions"]["allow"]
    assert "Bash(python ./read.py:*)" in allow


def test_runner_selection(project):
    code, out, _ = project("harness", "create", "demo", "reading", "--id", "c", "--runner", "codex")
    d = project.root / "harnesses" / "demo" / "stage-2-reading" / "harness-c"
    assert (d / "AGENTS.md").is_file() and (d / ".codex" / "rules" / "emt.rules").is_file()
    assert not (d / ".claude").exists() and not (d / "CLAUDE.md").exists()


def test_verify_detects_edits_and_refresh_restores(project):
    a, _ = create(project, "a")
    assert project("harness", "verify", "demo")[0] == 0
    (a / "CLAUDE.md").write_text("tampered", encoding="utf-8")
    (a / "read.py").unlink()
    code, out, _ = project("harness", "verify", "demo", "a")
    assert code == 1 and any("CLAUDE.md 与生成结果不一致" in p for p in out["a"]) and any("缺少 read.py" in p for p in out["a"])
    project("harness", "refresh", "demo", "a")
    assert project("harness", "verify", "demo")[0] == 0
    assert launch(a, "status")[0] == 0


def test_prompt_change_makes_harness_stale(project, tmp_path, monkeypatch):
    prompts = tmp_path / "prompts"
    shutil.copytree(INSTALL / "prompts", prompts)
    monkeypatch.setenv("EMT_PROMPTS", str(prompts))
    a, _ = create(project, "a")
    skill = prompts / "stage-2-reading" / "skill.md"
    skill.write_text(skill.read_text(encoding="utf-8") + "\n新增说明\n", encoding="utf-8")
    task = prompts / "stage-2-reading" / "task.md"
    task.write_text(task.read_text(encoding="utf-8") + "\n新增阶段任务\n", encoding="utf-8")
    code, out, _ = project("harness", "verify", "demo", "a")
    assert code == 1 and all("与生成结果不一致" in p for p in out["a"])
    project("harness", "refresh", "demo", "a")
    assert "新增说明" in (a / ".claude" / "skills" / "emt-reading" / "SKILL.md").read_text(encoding="utf-8")
    for name in ("AGENTS.md", "CLAUDE.md"):
        assert (a / name).read_text(encoding="utf-8").count("新增阶段任务") == 1
    assert project("harness", "verify", "demo")[0] == 0


def test_all_role_contracts_are_in_runner_instructions(project):
    from emt import stages
    from emt.database import Store
    from emt.documents.prompts import Prompts
    from emt.stages.common import prompt_values
    from harness_gen.generator import render
    with Store(project.db()) as store:
        for base in stages.registry().values():
            for role in base.roles or (None,):
                stage = base.as_role(role)
                assert "info" not in stage.commands
                args = prompt_values(store, stage, "a", "demo")
                task, sources = Prompts(project.layout).stage(stage, "task", args)
                d = project.layout.harness("demo", stage.folder, "a")
                files, used = render(project.layout, store, "demo", stage, "a", d, ["claude", "codex"])
                assert files["AGENTS.md"] == files["CLAUDE.md"]
                assert files["AGENTS.md"].count(task.rstrip()) == 1 and sources <= used
                assert all(f"`{cmd}`" in files["AGENTS.md"] for cmd in stage.commands)


def test_remove_archives_and_unregisters(project):
    a, _ = create(project, "a")
    (a / "draft.json").write_text("{}", encoding="utf-8")
    code, out, _ = project("harness", "remove", "demo", "a")
    assert code == 0 and not a.exists()
    assert (project.root / "harnesses" / "demo" / "stage-2-reading" / ".archive").is_dir()
    assert project("harness", "list", "demo")[1] == []


def test_remove_refreshes_sibling_claude_settings(project):
    create(project, "a")
    create(project, "b")
    code, out, _ = project("harness", "remove", "demo", "b")
    assert code == 0 and "a" in out["refreshed"]
    assert project("harness", "verify", "demo", "a")[0] == 0


def test_remove_refused_after_submission(project):
    a, _ = create(project, "a")
    (a / "r.json").write_text(json.dumps({"block": "b1", "summary": "s", "refs": ["1:0"], "findings": []}), encoding="utf-8")
    assert launch(a, "submit", "reading", "r.json")[0] == 0
    code, _, err = project("harness", "remove", "demo", "a")
    assert code == 2 and "disable" in err and a.exists()


def test_create_refuses_non_empty_directory(project):
    d = project.root / "harnesses" / "demo" / "stage-2-reading" / "harness-x"
    d.mkdir(parents=True)
    (d / "keep.txt").write_text("mine", encoding="utf-8")
    code, _, err = project("harness", "create", "demo", "reading", "--id", "x")
    assert code == 2 and (d / "keep.txt").read_text(encoding="utf-8") == "mine"


def test_layout_and_default_ids(project):
    for stage in ("inspection", "inspection", "reading"):
        assert project("harness", "create", "demo", stage)[0] == 0
    base = project.root / "harnesses" / "demo"
    assert sorted(p.name for p in (base / "stage-1-inspection").iterdir()) == ["harness-1", "harness-2"]
    assert [p.name for p in (base / "stage-2-reading").iterdir()] == ["harness-3"]
    assert (base / "stage-1-inspection" / "harness-1" / "inspect.py").is_file()
    stages = project("stages")[1]
    assert stages["inspection"]["folder"] == "stage-1-inspection"


def test_harness_moved_to_other_stage_folder_refused(project):
    a, _ = create(project, "a")
    wrong = project.root / "harnesses" / "demo" / "stage-1-inspection" / "harness-a"
    wrong.parent.mkdir(parents=True)
    shutil.copytree(a, wrong)
    code, _, err = launch(wrong, "status")
    assert code == 2 and "没有在项目中登记" in err
