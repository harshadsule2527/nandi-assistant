"""No installer, network access or physical GPU needed."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from nandi.models.readiness import gpu_smoke_test
from scripts import prepare_training


def fake_env(root):
    directory = root / ".venv-training"
    interpreter = directory / ("Scripts/python.exe" if prepare_training.os.name == "nt" else "bin/python")
    interpreter.parent.mkdir(parents=True)
    interpreter.touch()
    (directory / "pyvenv.cfg").write_text("include-system-site-packages = false\n", encoding="utf-8")
    return interpreter


def test_setup_checks_only_the_training_interpreter(tmp_path, monkeypatch):
    interpreter = fake_env(tmp_path)
    run = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(prepare_training.subprocess, "run", run)
    monkeypatch.setenv("PYTHONPATH", "other-env")
    assert prepare_training.prepare(tmp_path, False) == 0
    assert len(run.call_args_list) == 2
    for call in run.call_args_list:
        assert call.args[0][0] == str(interpreter)
        assert "PYTHONPATH" not in call.kwargs["env"]
        assert call.kwargs["env"]["UV_OFFLINE"] == "1"
    assert run.call_args.args[0][-4:] == ["nandi", "model", "check", "--probe-gpu"]


def test_installer_requires_wheels_and_disallows_remote_indexes(tmp_path, monkeypatch):
    interpreter = fake_env(tmp_path)
    run = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(prepare_training.subprocess, "run", run)
    monkeypatch.setattr(prepare_training.shutil, "which", lambda _: "uv")
    with pytest.raises(ValueError, match="No local wheel"):
        prepare_training.prepare(tmp_path, True)
    assert run.call_count == 1
    wheels = tmp_path / "training/wheels"
    wheels.mkdir(parents=True)
    (wheels / "synthetic.whl").touch()
    prepare_training.prepare(tmp_path, True)
    argv = run.call_args_list[-2].args[0]
    assert argv[argv.index("--python") + 1] == str(interpreter)
    assert argv[argv.index("--find-links") + 1] == str(wheels)
    assert {"--no-index", "--offline", "--no-cache", "--only-binary", ":all:"} <= set(argv)


def test_refuse_existing_environment_with_shared_packages(tmp_path, monkeypatch):
    fake_env(tmp_path)
    (tmp_path / ".venv-training/pyvenv.cfg").write_text("include-system-site-packages = true\n")
    run = Mock()
    monkeypatch.setattr(prepare_training.subprocess, "run", run)
    with pytest.raises(ValueError, match="isolation"):
        prepare_training.prepare(tmp_path, True)
    run.assert_not_called()


def test_gradient_math_on_cpu_without_accessing_cuda():
    torch = pytest.importorskip("torch")

    def cpu_ones(size, *, device, requires_grad):
        assert device == "cuda"
        return torch.ones(size, device="cpu", requires_grad=requires_grad)

    fake = SimpleNamespace(ones=cpu_ones, all=torch.all,
                           cuda=SimpleNamespace(mem_get_info=lambda: (2**20, 2**21),
                                                get_device_name=lambda _: "simulated"))
    assert "1 of 2 MiB" in gpu_smoke_test(fake)
