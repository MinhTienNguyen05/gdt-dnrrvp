import importlib.util
import os
from pathlib import Path


def test_launcher_installs_once_and_propagates_crawl_exit(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "launcher", Path(__file__).resolve().parents[1] / "run.py"
    )
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    monkeypatch.setattr(launcher, "__file__", str(tmp_path / "run.py"))
    monkeypatch.setattr(launcher.sys, "argv", ["run.py", "--captcha-mode", "manual"])
    monkeypatch.chdir(tmp_path)
    (tmp_path / "requirements.txt").write_text("example==1")
    python = tmp_path / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python.parent.mkdir(parents=True)
    python.touch()
    installs = []
    commands = []
    monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **kw: installs.append(a))

    def crawl(command, **kwargs):
        commands.append(command)
        assert kwargs["env"]["PYTHONUTF8"] == "1"
        return 3

    monkeypatch.setattr(launcher.subprocess, "call", crawl)
    assert launcher.main() == 3
    assert launcher.main() == 3
    assert len(installs) == 1
    assert len(commands) == 2
    assert "--reports-first" in commands[0] and "--repair-incomplete" in commands[0]
    assert commands[0][commands[0].index("--captcha-mode") + 1] == "manual"
