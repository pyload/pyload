from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from pyload.core.datatypes.pyfile import PyFile
from pyload.core.managers.file_manager import FileManager


def make_manager():
    core = MagicMock()
    core._ = lambda text: text
    core.thread_manager.processing_ids.return_value = []
    return FileManager(core)


def make_file(manager, file_id, package_id):
    return PyFile(
        manager,
        file_id,
        f"url-{file_id}",
        "old-name",
        0,
        8,
        "old error",
        "plugin",
        package_id,
        0,
    )


def test_restart_packages_reuses_package_data_and_groups_events():
    manager = make_manager()
    manager.get_packages_data = Mock(
        return_value={
            1: {"queue": True, "links": {10: {}, 11: {}}},
            2: {"queue": False, "links": {20: {}}},
        }
    )
    manager.package_cache.update(
        {
            1: SimpleNamespace(set_finished=True),
            2: SimpleNamespace(set_finished=True),
        }
    )
    manager.get_file = Mock()
    manager.get_package = Mock()
    cached_file = make_file(manager, 10, 1)

    manager.restart_packages([1, 2])

    assert cached_file.status == 3
    assert cached_file.name == cached_file.url
    assert cached_file.error == ""
    assert 10 not in manager.cache
    assert manager.package_cache[1].set_finished is False
    assert manager.package_cache[2].set_finished is False
    manager.get_packages_data.assert_called_once_with([1, 2])
    manager.get_file.assert_not_called()
    manager.get_package.assert_not_called()
    manager.pyload.db.get_file.assert_not_called()
    manager.pyload.db.get_package.assert_not_called()
    manager.pyload.db.update_link.assert_not_called()
    manager.pyload.db.restart_packages.assert_called_once_with([1, 2])

    events = [
        (call.args[0].type, call.args[0].id, call.args[0].destination)
        for call in manager.pyload.event_manager.add_event.call_args_list
    ]
    assert events == [
        ("file", 10, "queue"),
        ("file", 11, "queue"),
        ("pack", 1, "queue"),
        ("file", 20, "collector"),
        ("pack", 2, "collector"),
    ]


def test_restart_files_resets_file_without_per_file_database_sync():
    manager = make_manager()
    manager.get_package = Mock(return_value=SimpleNamespace(queue=False, extraction=0))
    pyfile = make_file(manager, 10, 1)

    manager.restart_files([10])

    assert pyfile.status == 3
    assert pyfile.name == pyfile.url
    assert pyfile.error == ""
    assert 10 not in manager.cache
    manager.pyload.db.restart_files.assert_called_once_with([10])
    manager.pyload.db.update_link.assert_not_called()
    event = manager.pyload.event_manager.add_event.call_args.args[0]
    assert (event.type, event.id, event.destination) == ("file", 10, "collector")
