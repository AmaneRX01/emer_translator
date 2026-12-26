import json
import shutil

from conftest import INSTALL, launch_process as launch


def make(project, hid="a", stage="reading"):
    code, out, err = project("harness", "create", "demo", stage, "--id", hid)
    assert code == 0, err
    return project.root / "harnesses" / "demo" / f"stage-2-{stage}" / f"harness-{hid}"


def test_workspace_instructions_and_reading(project):
    d = make(project)
    instructions = (d / "AGENTS.md").read_text(encoding="utf-8")
    assert "python ./read.py" in instructions and "逐块梗概" in instructions
    assert launch(d, "info")[0] == 2
    code, out, _ = launch(d, "block", "b1")
    assert code == 0 and "1:1 | text | 003 | 无名牌 | 黒い列車\n    二行目" in out


def test_submit_valid_and_invalid(project):
    d = make(project)
    (d / "ok.json").write_text(json.dumps({"block": "b1", "summary": "过桥", "refs": ["1:0"], "findings": []}), encoding="utf-8")
    code, out, _ = launch(d, "submit", "reading", "ok.json")
    assert code == 0 and out.strip() == "已入库 reading/b1"
    (d / "bad.json").write_text(json.dumps({"block": "b1", "summary": "x" * 301, "refs": ["2:0", "9:9"], "findings": [], "x": 1}),
                                encoding="utf-8")
    code, out, _ = launch(d, "submit", "reading", "bad.json")
    lines = out.splitlines()
    assert code == 1 and lines[0].startswith("未入库 reading/b1") and len(lines[1:]) == 5
    code, out, _ = launch(d, "status")
    assert code == 0 and out.splitlines()[0] == "梗概 1/2，未提交 b2"


def test_submit_only_reads_own_directory(project, tmp_path):
    d = make(project)
    (tmp_path / "outside.json").write_text("{}", encoding="utf-8")
    code, _, err = launch(d, "submit", "reading", "../../../../../outside.json")
    assert code == 2 and "本工作目录" in err


def test_only_stage_commands_exist(project):
    d = make(project)
    for argv in (["admin", "project", "list"], ["harness", "list", "demo"], ["search", "橋"]):
        code, _, err = launch(d, *argv)
        assert code == 2 and "invalid choice" in err
    for argv, flag in ((["block", "b1", "--json"], "--json"),
                       (["context", "b2", "--window", "all"], "--window")):
        code, out, err = launch(d, *argv)
        assert code == 2 and not out and flag in err


def test_admin_entry_refused_inside_harness(project):
    d = make(project)
    script = INSTALL / "cli" / "emt.py"
    assert launch(project.root, "project", "list", script=script)[0] == 0
    code, _, err = launch(d, "project", "list", script=script)
    assert code == 2 and "管理入口" in err


def test_renamed_launcher_refused(project):
    d = make(project)
    shutil.copy(d / "read.py", d / "translate.py")
    code, _, err = launch(d, "status", script=d / "translate.py")
    assert code == 2 and "只能使用 python ./read.py" in err


def test_copied_directory_refused(project):
    d = make(project)
    other = d.parent / "copy"
    shutil.copytree(d, other)
    code, _, err = launch(other, "status")
    assert code == 2 and "没有在项目中登记" in err


def test_disabled_harness_refused(project):
    d = make(project)
    project("harness", "disable", "demo", "a")
    code, _, err = launch(d, "status")
    assert code == 2 and "停用" in err
    project("harness", "enable", "demo", "a")
    assert launch(d, "status")[0] == 0


def test_files_in_harness_cannot_shadow_imports(project):
    d = make(project)
    (d / "json.py").write_text("raise SystemExit('hijacked')", encoding="utf-8")
    (d / "emt").mkdir()
    (d / "emt" / "__init__.py").write_text("raise SystemExit('hijacked')", encoding="utf-8")
    code, out, err = launch(d, "status", script=d / "read.py")
    assert code == 0 and "hijacked" not in out + err
