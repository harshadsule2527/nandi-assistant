"""Known-good snapshots, restore/undo, automatic config rollback."""

import sqlite3
from types import SimpleNamespace

import pytest

from nandi.config import Config
from nandi.health.checks import FAIL, OK, ConfigCheck, DatabaseCheck
from nandi.health.cli import snapshot_restore
from nandi.health.snapshots import PERMISSIONS_FILE, SnapshotManager
from nandi.health.supervisor import supervise


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "nandi"
    (root / "config").mkdir(parents=True)
    (root / "data").mkdir()
    (root / "config" / "nandi.toml").write_text('[app]\nname = "Nandi"\n', encoding="utf-8")
    (root / "config" / "permissions.toml").write_text('[filesystem]\nallow = ["a"]\n', encoding="utf-8")
    db = root / "data" / "nandi.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE notes (text TEXT)")
    conn.execute("INSERT INTO notes VALUES ('before')")
    conn.commit()
    conn.close()
    return root


def _mgr(root, **kw):
    return SnapshotManager(root, root / "data" / "snapshots", [root / "data" / "nandi.db"], **kw)


def _report(status):
    return SimpleNamespace(status=status)


def _notes(db):
    conn = sqlite3.connect(db)
    try:
        return [r[0] for r in conn.execute("SELECT text FROM notes ORDER BY rowid")]
    finally:
        conn.close()


def test_snapshot_captures_config_and_data(project):
    mgr = _mgr(project)
    snap = mgr.create(health_status="ok")
    assert snap.healthy and snap.label == "manual"
    assert set(snap.files) == {"config/nandi.toml", PERMISSIONS_FILE}
    assert snap.databases == {"data/nandi.db": (snap.path / "data" / "nandi.db").stat().st_size}
    assert _notes(snap.path / "data" / "nandi.db") == ["before"]
    assert [s.id for s in mgr.snapshots()] == [snap.id]
    assert mgr.latest_good().id == snap.id
    assert not mgr.create(health_status="fail").healthy
    assert not mgr.create().healthy                     # not checked = not known-good
    assert mgr.latest_good().id == snap.id


def test_restore_config_and_undo(project):
    mgr = _mgr(project)
    snap = mgr.create(health_status="ok")
    nandi_toml = project / "config" / "nandi.toml"
    nandi_toml.write_text("[app\nbroken", encoding="utf-8")
    (project / "config" / "nandi.local.toml").write_text('[app]\nname = "X"\n', encoding="utf-8")
    assert mgr.config_diff(snap) == {"config/nandi.local.toml": "added since", "config/nandi.toml": "changed"}

    before, restored = mgr.restore(snap.id, data=False)
    assert restored == ["config/nandi.local.toml", "config/nandi.toml"]
    assert nandi_toml.read_text(encoding="utf-8") == '[app]\nname = "Nandi"\n'
    assert not (project / "config" / "nandi.local.toml").exists()
    assert before.label == f"pre-restore {snap.id}" and not before.healthy

    mgr.restore(before.id, data=False)                  # undo the rollback
    assert nandi_toml.read_text(encoding="utf-8") == "[app\nbroken"
    assert (project / "config" / "nandi.local.toml").exists()


def test_restore_data_into_a_live_database(project):
    mgr = _mgr(project)
    db = project / "data" / "nandi.db"
    snap = mgr.create(health_status="ok")
    live = sqlite3.connect(db)                           # Nandi still has it open
    try:
        live.execute("INSERT INTO notes VALUES ('after')")
        live.commit()
        _, restored = mgr.restore(snap.id, config=False)
        assert restored == ["data/nandi.db"]
        assert [r[0] for r in live.execute("SELECT text FROM notes")] == ["before"]
    finally:
        live.close()


def test_automatic_rollback_skips_permissions_and_data(project):
    mgr = _mgr(project)
    assert mgr.rollback_config() is None                 # nothing known-good yet
    good = mgr.create(health_status="ok")
    assert mgr.rollback_config() is None                 # config unchanged: not the cause

    perms = project / "config" / "permissions.toml"
    perms.write_text('[filesystem]\nallow = []\n', encoding="utf-8")   # you narrowed access
    assert mgr.rollback_config() is None                 # never auto-restored

    (project / "config" / "nandi.toml").write_text("broken = [", encoding="utf-8")
    conn = sqlite3.connect(project / "data" / "nandi.db")
    conn.execute("INSERT INTO notes VALUES ('kept')")
    conn.commit()
    conn.close()
    snap, files = mgr.rollback_config()
    assert snap.id == good.id and files == ["config/nandi.toml"]
    assert perms.read_text(encoding="utf-8") == '[filesystem]\nallow = []\n'
    assert _notes(project / "data" / "nandi.db") == ["before", "kept"]


def test_after_health_snapshots_when_due_or_config_changed(project):
    mgr = _mgr(project, min_interval_hours=24)
    assert mgr.after_health(_report(FAIL)) is None
    first = mgr.after_health(_report(OK))
    assert first is not None and first.label == "auto"
    assert mgr.after_health(_report("warn")) is None     # recent and nothing changed
    (project / "config" / "nandi.toml").write_text('[app]\nname = "Nandi2"\n', encoding="utf-8")
    second = mgr.after_health(_report(OK))
    assert second is not None and second.id != first.id  # a working edit becomes known-good


def test_prune_keeps_newest_and_the_known_good_one(project):
    mgr = _mgr(project, keep=3)
    good = mgr.create(health_status="ok")
    for _ in range(4):
        mgr.create(health_status="fail")
    ids = [s.id for s in mgr.snapshots()]
    assert len(ids) == 4 and good.id in ids


def test_get_rejects_paths(project):
    mgr = _mgr(project)
    mgr.create()
    for bad in ["../nandi", "..", "", ".lock", "x/y"]:
        with pytest.raises(KeyError):
            mgr.get(bad)


def test_config_check_and_database_restore_hint(project, tmp_path):
    assert ConfigCheck(project / "config").run() == (OK, "2 files parse")
    (project / "config" / "nandi.toml").write_text("name = ", encoding="utf-8")
    status, detail = ConfigCheck(project / "config").run()
    assert status == FAIL and "nandi.toml" in detail

    mgr = _mgr(project)
    good = mgr.create(health_status="ok")
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"garbage" * 500)
    status, detail = DatabaseCheck(bad, snapshots=mgr).run()
    assert status == FAIL and f"nandi snapshot restore {good.id} --only data" in detail


def test_cli_restore_needs_confirmation(project, capsys):
    mgr = _mgr(project)
    snap = mgr.create(health_status="ok")
    (project / "config" / "nandi.toml").write_text("changed = 1\n", encoding="utf-8")
    config = Config({"memory": {"db_path": "data/nandi.db"}}, project)
    assert snapshot_restore(config, snap.id) == 1        # pytest's stdin isn't a terminal
    assert "--yes" in capsys.readouterr().out
    assert (project / "config" / "nandi.toml").read_text(encoding="utf-8") == "changed = 1\n"
    assert snapshot_restore(config, snap.id, only="config", yes=True) == 0
    assert (project / "config" / "nandi.toml").read_text(encoding="utf-8") == '[app]\nname = "Nandi"\n'
    assert "Undo with" in capsys.readouterr().out


# -- supervisor + rollback -----------------------------------------------------


class _Proc:
    def __init__(self, code):
        self.code = code

    def wait(self, timeout=None):
        return self.code


def _popen(codes, started):
    def popen(cmd, **kwargs):
        started.append(cmd)
        return _Proc(codes.pop(0))
    return popen


def test_supervisor_rolls_back_config_once_on_a_crash_loop():
    started, told, calls = [], [], []

    def rollback():
        calls.append(1)
        return "restored config/nandi.toml from known-good snapshot X"

    code = supervise(["serve"], max_restarts=2, popen=_popen([1, 1, 1, 0], started),
                     sleep=lambda s: None, clock=lambda: 0.0,
                     notify=lambda title, text: told.append(title), rollback=rollback)
    assert code == 0 and len(started) == 4 and calls == [1]
    assert told == ["Nandi rolled back its config"]


def test_supervisor_gives_up_if_rollback_does_not_help():
    started, told, calls = [], [], []

    def rollback():
        calls.append(1)
        return "restored config/nandi.toml"

    code = supervise(["serve"], max_restarts=1, popen=_popen([1] * 10, started), sleep=lambda s: None,
                     clock=lambda: 0.0, notify=lambda title, text: told.append(text), rollback=rollback)
    assert code == 1 and calls == [1] and len(started) == 4
    assert "didn't help" in told[-1]


def test_supervisor_gives_up_when_there_is_nothing_to_roll_back():
    started, calls = [], []
    code = supervise(["serve"], max_restarts=1, popen=_popen([1] * 10, started), sleep=lambda s: None,
                     clock=lambda: 0.0, rollback=lambda: calls.append(1))
    assert code == 1 and calls == [1] and len(started) == 2
