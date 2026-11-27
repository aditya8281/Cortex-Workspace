"""Tests for FileWatcherV2."""

import tempfile

from backend.app.services.awareness.file_watcher import FileChange, FileWatcherV2, _ChangeHandler


def test_file_change_dataclass():
    change = FileChange(path="/tmp/test.py", event_type="created")
    assert change.path == "/tmp/test.py"
    assert change.event_type == "created"
    assert change.old_path is None
    assert change.timestamp > 0


def test_watcher_init():
    watcher = FileWatcherV2(debounce_seconds=1.0)
    assert not watcher.is_running
    assert watcher.watched_count == 0


def test_watcher_set_callback():
    watcher = FileWatcherV2()
    called = []
    watcher.set_callback(lambda c: called.append(c))
    assert watcher._on_change is not None


def test_watcher_watch_nonexistent():
    watcher = FileWatcherV2()
    assert not watcher.watch("/nonexistent/path/that/does/not/exist")


def test_handler_ignores_skip_dirs():
    changes = []
    handler = _ChangeHandler(lambda c: changes.append(c), debounce_seconds=0)

    class FakeEvent:
        is_directory = False
        src_path = "/repo/node_modules/package/index.js"

    handler.on_created(FakeEvent())
    assert len(changes) == 0


def test_handler_processes_normal_files():
    changes = []
    handler = _ChangeHandler(lambda c: changes.append(c), debounce_seconds=0)

    class FakeEvent:
        is_directory = False
        src_path = "/repo/src/main.py"

    handler.on_created(FakeEvent())
    assert len(changes) == 1
    assert changes[0].event_type == "created"


def test_handler_debounce_delays_not_drops():
    """Debounce must coalesce bursts, not discard events (P1-75)."""
    import time

    changes = []
    handler = _ChangeHandler(lambda c: changes.append(c), debounce_seconds=0.1)

    class FakeEvent:
        is_directory = False
        src_path = "/repo/src/main.txt"

    handler.on_created(FakeEvent())
    handler.on_modified(FakeEvent())
    # Nothing delivered yet — debounce delays
    assert changes == []

    deadline = time.time() + 2.0
    while not changes and time.time() < deadline:
        time.sleep(0.02)

    # Latest event wins, but it is delivered (not dropped)
    assert len(changes) == 1
    assert changes[0].event_type == "modified"


def test_handler_delivers_distinct_paths():
    """Debounce must not suppress events for different paths."""
    import time

    changes = []
    handler = _ChangeHandler(lambda c: changes.append(c), debounce_seconds=0.1)

    class FakeEvent:
        is_directory = False

        def __init__(self, path):
            self.src_path = path

    handler.on_created(FakeEvent("/repo/a.py"))
    handler.on_created(FakeEvent("/repo/b.py"))

    deadline = time.time() + 2.0
    while len(changes) < 2 and time.time() < deadline:
        time.sleep(0.02)

    assert {c.path for c in changes} == {"/repo/a.py", "/repo/b.py"}


def test_handler_move_event():
    changes = []
    handler = _ChangeHandler(lambda c: changes.append(c), debounce_seconds=0)

    class FakeEvent:
        is_directory = False
        src_path = "/repo/old.py"
        dest_path = "/repo/new.py"

    handler.on_moved(FakeEvent())
    assert len(changes) == 1
    assert changes[0].event_type == "moved"
    assert changes[0].old_path == "/repo/old.py"
    assert changes[0].path == "/repo/new.py"


def test_watcher_start_stop():
    watcher = FileWatcherV2()
    with tempfile.TemporaryDirectory() as tmpdir:
        watcher.watch(tmpdir)
        watcher.start()
        assert watcher.is_running
        watcher.stop()
        assert not watcher.is_running


def test_watcher_unwatch_releases_watch(tmp_path):
    """unwatch() must release the OS watch instead of raising AttributeError (P0-29)."""
    watcher = FileWatcherV2()
    watcher.watch(str(tmp_path))
    watcher.start()
    assert watcher.watched_count == 1
    assert watcher.unwatch(str(tmp_path)) is True
    assert watcher.watched_count == 0
    watcher.stop()


def test_watcher_start_preserves_scheduled_watches(tmp_path):
    """start() must not replace the observer and orphan existing watches (P0-30)."""
    watcher = FileWatcherV2()
    assert watcher.watch(str(tmp_path)) is True
    observer = watcher._observer
    watcher.start()
    assert watcher._observer is observer
    assert watcher.watched_count == 1
    watcher.stop()


def test_watcher_callback_set_after_watch_is_used(tmp_path):
    """A callback registered after watch() must still receive events (P0-31)."""
    watcher = FileWatcherV2(debounce_seconds=0)
    watcher.watch(str(tmp_path))
    changes = []
    watcher.set_callback(lambda c: changes.append(c))

    class FakeEvent:
        is_directory = False
        src_path = str(tmp_path / "note.md")

    handler = watcher._handlers[str(tmp_path)]
    handler.on_created(FakeEvent())

    assert len(changes) == 1
    assert changes[0].path == str(tmp_path / "note.md")
    watcher.stop()
