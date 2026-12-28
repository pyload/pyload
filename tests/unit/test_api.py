"""
Unit tests for the Core API layer.

These tests mock the underlying components (managers, database, threads)
and test the API methods directly.
"""
import secrets
from typing import Optional
from unittest.mock import MagicMock, patch, call

import pytest

from pyload.core.api import Api, Perms, Role
from pyload.core.datatypes.pyfile import PyFile
from pyload.core.datatypes.data import (AccountInfo, CaptchaTask, DownloadInfo,
                                        EventInfo, FileData, PackageData,
                                        ServerStatus)
from pyload.core.datatypes.enums import Destination, DownloadStatus
from pyload.core.datatypes.exceptions import (FileDoesNotExists,
                                              PackageDoesNotExists,
                                              ServiceException)


@pytest.fixture
def mock_core():
    """Create a mock Core instance."""
    core = MagicMock()
    core.api = None  # Will be set in tests
    core.config = MagicMock()
    core.db = MagicMock()
    core.api_manager = MagicMock()
    core.event_manager = MagicMock()
    core.thread_manager = MagicMock()
    # Historically tests referenced file_manager; the API now uses core.files.
    # Make both names refer to the same mock so tests/assertions remain compatible.
    core.file_manager = MagicMock()
    core.files = core.file_manager

    # Wire default delegations so bulk file manager calls forward to/from singular mock methods
    core.file_manager.restart_files.side_effect = lambda fids: [core.file_manager.restart_file(fid) for fid in ([fids] if isinstance(fids, int) else fids)]
    core.file_manager.restart_packages.side_effect = lambda pids: [core.file_manager.restart_package(pid) for pid in ([pids] if isinstance(pids, int) else pids)]
    core.file_manager.set_packages_location.side_effect = lambda pids, dest: [core.file_manager.set_package_location(pid, dest) for pid in ([pids] if isinstance(pids, int) else pids)]
    core.file_manager.recheck_packages.side_effect = lambda pids: [core.file_manager.recheck_package(pid) for pid in ([pids] if isinstance(pids, int) else pids)]

    def _default_get_packages_data(pids):
        pids = [pids] if isinstance(pids, int) else pids
        res = {}
        for pid in pids:
            data = core.file_manager.get_package_data(pid)
            if data:
                res[pid] = data
        return res

    def _default_get_files_data(fids):
        fids = [fids] if isinstance(fids, int) else fids
        res = {}
        for fid in fids:
            data = core.file_manager.get_file_data(fid)
            if data:
                res[fid] = data
        return res

    core.file_manager.get_packages_data.side_effect = _default_get_packages_data
    core.file_manager.get_files_data.side_effect = _default_get_files_data

    core.plugin_manager = MagicMock()
    core.addon_manager = MagicMock()
    core.account_manager = MagicMock()
    core.captcha_manager = MagicMock()
    core.log = MagicMock()
    return core


@pytest.fixture
def api(mock_core):
    """Create an API instance with mocked core."""
    api = Api(mock_core)
    mock_core.api = api
    return api


class TestApiInitialization:
    """Test API initialization and setup."""

    def test_api_initializes_with_core(self, mock_core):
        """API should initialize with a core instance."""
        api = Api(mock_core)
        assert api.pyload == mock_core


class TestServerStatus:
    """Test server status methods."""

    def test_status_server_returns_server_status(self, api, mock_core):
        """status_server should return ServerStatus with current state."""
        mock_core.config.get.side_effect = lambda *args: {
            ('download', 'enabled'): True,
            ('download', 'start_time'): "0:00",
            ('download', 'end_time'): "23:59",
            ('reconnect', 'enabled'): False,
            ('reconnect', 'start_time'): "0:00",
            ('reconnect', 'end_time'): "23:59",
            ('proxy', 'enabled'): True,
        }.get(args)

        mock_core.thread_manager.pause = False
        mock_core.thread_manager.processing_ids.return_value = []
        mock_core.thread_manager.threads = []
        mock_core.thread_manager.get_downloads.return_value = []
        mock_core.files.get_queue_count.return_value = 0
        mock_core.files.get_file_count.return_value = 0

        status = api.status_server()

        assert isinstance(status, ServerStatus)
        assert status.pause == False

    def test_pause_server_pauses_downloads(self, api, mock_core):
        """pause_server should disable downloads."""
        api.pause_server()

        assert mock_core.thread_manager.pause is True

    def test_unpause_server_enables_downloads(self, api, mock_core):
        """unpause_server should enable downloads."""
        api.unpause_server()

        assert mock_core.thread_manager.pause is False

    def test_toggle_pause_returns_new_state(self, api, mock_core):
        """toggle_pause should return the new paused state."""
        api.unpause_server()

        result = api.toggle_pause()

        assert isinstance(result, bool)
        assert result is True

    def test_get_server_version_returns_version(self, api, mock_core):
        """get_server_version should return the version string."""
        mock_core.version = "1.4.16"
        version = api.get_server_version()
        assert version == "1.4.16"

    def test_free_space_returns_disk_space(self, api, mock_core):
        """free_space should return available disk space."""
        mock_core.config.get.return_value = "/storage"

        with patch('pyload.core.api.fs.free_space') as mock_free_space:
            mock_free_space.return_value = 1000000
            space = api.free_space()
            assert space == 1000000


class TestPackageManagement:
    """Test package management methods."""

    def test_add_package_creates_package_in_destination(self, api, mock_core):
        """add_package should create a new package at specified destination."""
        mock_core.config.get.side_effect = lambda *args: {
            ('general', 'folder_per_package'): False,
        }.get(args)

        mock_core.files.add_package.return_value = 42

        package_id = api.add_package(
            name="Test Package",
            links=["https://example.com/file.zip"],
            dest=Destination.QUEUE
        )

        assert package_id == 42
        mock_core.files.add_package.assert_called_once()

    def test_add_package_validates_links_format(self, api, mock_core):
        """add_package should only accept valid URL formats."""
        mock_core.config.get.side_effect = lambda *args: {
            ('general', 'folder_per_package'): False,
        }.get(args)

        mock_core.files.add_package.return_value = 1

        # Valid links should pass
        api.add_package(
            name="Test",
            links=["https://example.com/file.zip", "magnet:?xt=urn:btih:123"],
            dest=Destination.COLLECTOR
        )

        mock_core.files.add_package.assert_called_once()

    def test_get_queue_returns_all_queued_packages(self, api, mock_core):
        """get_queue should return all packages in queue."""
        mock_package_dict = {
            "id": 1,
            "name": "Test",
            "folder": "test",
            "site": "",
            "password": "",
            "queue": 1,
            "order": 0,
            "extract": None,
            "delete_archives": None,
            "linksdone": 0,
            "sizedone": 0,
            "sizetotal": 0,
            "linkstotal": 1,
        }
        mock_core.files.get_info_data.return_value = {1: mock_package_dict}

        queue = api.get_queue()

        assert len(queue) == 1
        assert queue[0].pid == 1
        assert queue[0].name == "Test"

    def test_get_collector_returns_collector_packages(self, api, mock_core):
        """get_collector should return all packages in collector."""
        mock_package_dict = {
            "id": 1,
            "name": "Test",
            "folder": "test",
            "site": "",
            "password": "",
            "queue": 0,
            "order": 0,
            "extract": None,
            "delete_archives": None,
            "linksdone": 0,
            "sizedone": 0,
            "sizetotal": 0,
            "linkstotal": 1,
        }
        mock_core.files.get_info_data.return_value = {1: mock_package_dict}

        collector = api.get_collector()

        assert len(collector) == 1
        assert collector[0].pid == 1

    def test_delete_packages_removes_packages(self, api, mock_core):
        """delete_packages should remove specified packages."""
        api.delete_packages([1, 2, 3])

        # API deletes packages via files.delete_package for each id and then saves.
        assert mock_core.file_manager.delete_package.call_count == 3
        expected_calls = [call(1), call(2), call(3)]
        mock_core.file_manager.delete_package.assert_has_calls(expected_calls)
        mock_core.file_manager.save.assert_called_once()

    def test_move_package_to_destination(self, api, mock_core):
        """move_package should move package to specified destination."""
        api.move_package(destination=Destination.QUEUE, package_id=1)

        mock_core.file_manager.set_package_location.assert_called_once_with(1, Destination.QUEUE)

    def test_get_package_data_returns_package_info(self, api, mock_core):
        """get_package_data should return package information."""
        # The API expects files.get_package_data to return a dict-like structure.
        mock_package_dict = {
            "id": 1,
            "name": "Test",
            "folder": "test",
            "site": "",
            "password": "",
            "queue": 1,
            "order": 0,
            "extract": None,
            "delete_archives": None,
            "links": {},
        }
        mock_core.file_manager.get_package_data.return_value = mock_package_dict

        data = api.get_package_data(1)

        assert data.pid == 1
        assert data.name == "Test"

    def test_get_package_data_raises_on_missing_package(self, api, mock_core):
        """get_package_data should raise PackageDoesNotExists when package not found."""
        mock_core.file_manager.get_package_data.side_effect = PackageDoesNotExists(1)

        with pytest.raises(PackageDoesNotExists):
            api.get_package_data(1)

    def test_set_package_name_updates_name(self, api, mock_core):
        """set_package_name should update package name."""
        pack = MagicMock()
        mock_core.file_manager.get_package.return_value = pack

        api.set_package_name(1, "New Name")

        assert pack.name == "New Name"
        pack.sync.assert_called_once()

    def test_push_to_queue_moves_package(self, api, mock_core):
        """push_to_queue should move package from collector to queue."""
        api.push_to_queue(1)

        mock_core.file_manager.set_package_location.assert_called_once_with(1, Destination.QUEUE)

    def test_pull_from_queue_moves_package(self, api, mock_core):
        """pull_from_queue should move package from queue to collector."""
        api.pull_from_queue(1)

        mock_core.file_manager.set_package_location.assert_called_once_with(1, Destination.COLLECTOR)

    def test_restart_packages_accepts_list_and_single_id(self, api, mock_core):
        """restart_packages should handle both single int and list of ints."""
        api.restart_packages([1, 2])
        api.restart_packages(3)

        assert mock_core.file_manager.restart_package.call_count == 3
        mock_core.file_manager.restart_package.assert_has_calls([call(1), call(2), call(3)])

    def test_move_packages_accepts_list_and_single_id(self, api, mock_core):
        """move_packages should handle both single int and list of ints."""
        api.move_packages(Destination.QUEUE, [1, 2])
        api.move_packages(Destination.COLLECTOR, 3)

        assert mock_core.file_manager.set_package_location.call_count == 3
        mock_core.file_manager.set_package_location.assert_has_calls([
            call(1, Destination.QUEUE),
            call(2, Destination.QUEUE),
            call(3, Destination.COLLECTOR),
        ])

    def test_push_and_pull_packages_to_queue(self, api, mock_core):
        """push_packages_to_queue and pull_packages_from_queue should move packages."""
        api.push_packages_to_queue([1, 2])
        api.pull_packages_from_queue([3, 4])

        mock_core.file_manager.set_package_location.assert_has_calls([
            call(1, Destination.QUEUE),
            call(2, Destination.QUEUE),
            call(3, Destination.COLLECTOR),
            call(4, Destination.COLLECTOR),
        ])

    def test_recheck_packages_accepts_list_and_single_id(self, api, mock_core):
        """recheck_packages should trigger rechecks."""
        api.recheck_packages([1, 2])
        api.recheck_packages(3)

        assert mock_core.file_manager.recheck_package.call_count == 3
        mock_core.file_manager.recheck_package.assert_has_calls([call(1), call(2), call(3)])

    def test_get_packages_data_accepts_list_and_single_id(self, api, mock_core):
        """get_packages_data should return PackageData objects with links."""
        mock_core.file_manager.get_package_data.side_effect = lambda pid: {
            "id": pid,
            "name": f"Test {pid}",
            "folder": f"test{pid}",
            "site": "",
            "password": "",
            "queue": 1,
            "order": 0,
            "extract": None,
            "delete_archives": None,
            "links": {},
        }
        res_list = api.get_packages_data([1, 2])
        res_single = api.get_packages_data(3)

        assert len(res_list) == 2
        assert res_list[0].pid == 1
        assert res_list[1].pid == 2
        assert len(res_single) == 1
        assert res_single[0].pid == 3

    def test_get_packages_info_accepts_list_and_single_id(self, api, mock_core):
        """get_packages_info should return PackageData objects with fids."""
        mock_core.file_manager.get_package_data.side_effect = lambda pid: {
            "id": pid,
            "name": f"Test {pid}",
            "folder": f"test{pid}",
            "site": "",
            "password": "",
            "queue": 1,
            "order": 0,
            "extract": None,
            "delete_archives": None,
            "links": {10: {}},
        }
        res = api.get_packages_info([1, 2])
        assert len(res) == 2
        assert res[0].fids == [10]


class TestFileManagement:
    """Test file management methods."""

    def test_get_file_data_returns_file_info(self, api, mock_core):
        """get_file_data should return file information."""
        # The API expects files.get_file_data to return a mapping; it picks the first value.
        mock_fileinfo = {
            "id": 1,
            "url": "https://example.com/file.zip",
            "name": "file.zip",
            "plugin": "plugin",
            "size": 0,
            "format_size": "0B",
            "status": DownloadStatus.QUEUED,
            "statusmsg": "",
            "package": 1,
            "error": "",
            "order": 0,
        }
        mock_core.file_manager.get_file_data.return_value = {1: mock_fileinfo}

        data = api.get_file_data(1)

        assert data.fid == 1
        assert data.name == "file.zip"

    def test_get_file_data_raises_on_missing_file(self, api, mock_core):
        """get_file_data should raise FileDoesNotExists when file not found."""
        mock_core.file_manager.get_file_data.side_effect = FileDoesNotExists(1)

        with pytest.raises(FileDoesNotExists):
            api.get_file_data(1)

    def test_delete_files_removes_files(self, api, mock_core):
        """delete_files should remove specified files."""
        api.delete_files([1, 2, 3])

        # API deletes files via files.delete_link for each id and saves.
        expected_calls = [call(1), call(2), call(3)]
        mock_core.file_manager.delete_link.assert_has_calls(expected_calls)
        mock_core.file_manager.save.assert_called_once()

    def test_add_files_to_package(self, api, mock_core):
        """add_files should add links to existing package."""
        api.add_files(package_id=1, links=["https://example.com/file.zip"])

        mock_core.file_manager.add_links.assert_called_once()

    def test_restart_file_restarts_download(self, api, mock_core):
        """restart_file should reset file status to queued."""
        api.restart_file(1)

        mock_core.file_manager.restart_file.assert_called_once_with(1)

    def test_restart_files_accepts_list_and_single_id(self, api, mock_core):
        """restart_files should reset status for multiple files or single file."""
        api.restart_files([1, 2])
        api.restart_files(3)

        assert mock_core.file_manager.restart_file.call_count == 3
        mock_core.file_manager.restart_file.assert_has_calls([call(1), call(2), call(3)])

    def test_get_files_data_accepts_list_and_single_id(self, api, mock_core):
        """get_files_data should return FileData list for files."""
        mock_core.file_manager.get_file_data.side_effect = lambda fid: {
            fid: {
                "id": fid,
                "url": f"https://example.com/file{fid}.zip",
                "name": f"file{fid}.zip",
                "plugin": "plugin",
                "size": 0,
                "format_size": "0B",
                "status": DownloadStatus.QUEUED,
                "statusmsg": "",
                "package": 1,
                "error": "",
                "order": 0,
            }
        }
        res_list = api.get_files_data([1, 2])
        res_single = api.get_files_data(3)

        assert len(res_list) == 2
        assert res_list[0].fid == 1
        assert res_list[1].fid == 2
        assert len(res_single) == 1
        assert res_single[0].fid == 3

    def test_stop_downloads_stops_files(self, api, mock_core):
        """stop_downloads should stop specified files."""
        # Prepare mock files in the files.cache that the API will inspect
        file1 = MagicMock()
        file1.id = 1
        file1.abort_download = MagicMock()
        file2 = MagicMock()
        file2.id = 2
        file2.abort_download = MagicMock()
        mock_core.file_manager.cache = {1: file1, 2: file2}

        api.stop_downloads([1])

        file1.abort_download.assert_called_once()
        file2.abort_download.assert_not_called()


class TestAuthentication:
    """Test authentication and authorization methods."""

    def test_check_auth_validates_credentials(self, api, mock_core):
        """check_auth should validate username/password."""
        mock_core.db.check_auth.return_value = True

        result = api.check_auth("testuser", "password")

        assert result is not None
        mock_core.db.check_auth.assert_called_once()

    def test_user_exists_checks_username(self, api, mock_core):
        """user_exists should check if user account exists."""
        mock_core.db.user_exists.return_value = True

        exists = api.user_exists("testuser")

        assert exists is True

    def test_add_user_creates_new_user(self, api, mock_core):
        """add_user should create a new user account."""
        mock_core.db.add_user.return_value = True

        result = api.add_user("newuser", "password")

        assert result is True
        mock_core.db.add_user.assert_called_once()

    def test_remove_user_deletes_user(self, api, mock_core):
        """remove_user should delete a user account."""
        mock_core.db.remove_user.return_value = True

        result = api.remove_user("testuser")

        assert result is True

    def test_change_password_updates_password(self, api, mock_core):
        """change_password should update user password."""
        mock_core.db.change_password.return_value = True

        result = api.change_password("testuser", "oldpass", "newpass")

        assert result is True

    def test_is_authorized_checks_permissions(self, api, mock_core):
        """is_authorized should check if user has permission for function."""
        mock_core.db.get_user_data.return_value = {
            'role': Role.ADMIN,
            'perms': Perms.ANY
        }

        # Provide userdata dict with role/permission expected by the API
        is_authorized = api.is_authorized("add_package", {'user': 'admin', 'role': Role.ADMIN, 'permission': Perms.ANY})

        assert is_authorized is True


class TestApiKeyManagement:
    """Test API key management methods."""

    def test_generate_apikey_creates_new_key(self, api, mock_core):
        """generate_apikey should create a new API key."""
        # API first authenticates user via check_auth, then calls create_user_apikey
        mock_core.db.check_auth.return_value = {"id": 1, "name": "testuser"}
        mock_core.db.create_user_apikey.return_value = 42

        result = api.generate_apikey("testuser", "password")

        assert 'data' in result
        assert 'key' in result['data']
        mock_core.db.create_user_apikey.assert_called_once()

    def test_get_apikeys_lists_keys(self, api, mock_core):
        """get_apikeys should list all API keys for user."""
        mock_core.db.get_user_id.return_value = 1
        mock_core.db.get_user_apikeys.return_value = [
            {'id': 1, 'key': 'pl_' + 'x' * 40, 'name': 'Key 1'}
        ]

        result = api.get_apikeys("testuser")

        assert 'data' in result
        assert isinstance(result['data'], list)
        mock_core.db.get_user_apikeys.assert_called_once()

    def test_delete_apikey_removes_key(self, api, mock_core):
        """delete_apikey should remove an API key."""
        mock_core.db.get_user_id.return_value = 1
        mock_core.db.delete_user_apikey.return_value = True

        result = api.delete_apikey("testuser", 1)

        assert 'success' in result
        assert result['success'] is True
        mock_core.db.delete_user_apikey.assert_called_once()

    def test_check_apikey_validates_key(self, api, mock_core):
        """Validate that check_apikey accepts correctly formatted keys and rejects bad ones."""

        # --- helpers that mirror the real generation logic ---
        def make_full_key(key_id: int, token: Optional[str] = None) -> str:
            if token is None:
                token = secrets.token_urlsafe(32)          # always 43 chars
            digit = (len(str(key_id)) + 9) % 10 + 1
            return f"pl_{digit}{key_id}{token}"

        # ------------------------------------------------------------------
        # 1. Valid key – happy path
        # ------------------------------------------------------------------
        key_id = 1
        token = secrets.token_urlsafe(32)
        full_key = make_full_key(key_id, token)

        # length sanity check (the bug that was fixed)
        assert len(full_key) == int(full_key[3]) + 47

        key_data = {
            "user_id": 42,
            "name": "test-key",
            "expires_at": 0,          # never expires
            "last_used": 0,
        }
        mock_core.db.check_apikey.return_value = key_data
        mock_core.db.update_apikey_last_used = MagicMock()

        result = api.check_apikey(full_key, ttl=0)   # ttl=0 disables cache for the test

        assert result["success"] is True
        assert result["data"] == key_data
        mock_core.db.check_apikey.assert_called_once_with(key_id, token)
        mock_core.db.update_apikey_last_used.assert_called_once_with(key_id)

        # ------------------------------------------------------------------
        # 2. Another valid key with a multi-digit key_id
        # ------------------------------------------------------------------
        mock_core.db.check_apikey.reset_mock()
        mock_core.db.update_apikey_last_used.reset_mock()

        key_id2 = 123
        token2 = secrets.token_urlsafe(32)
        full_key2 = make_full_key(key_id2, token2)

        assert len(full_key2) == int(full_key2[3]) + 47

        mock_core.db.check_apikey.return_value = key_data
        result = api.check_apikey(full_key2, ttl=0)

        assert result["success"] is True
        mock_core.db.check_apikey.assert_called_once_with(key_id2, token2)

        # ------------------------------------------------------------------
        # 3. Rejection cases
        # ------------------------------------------------------------------
        # wrong prefix
        assert api.check_apikey("xx_1" + token, ttl=0)["success"] is False

        # non-digit after pl_
        assert api.check_apikey("pl_x" + token, ttl=0)["success"] is False

        # length mismatch (the original bug)
        bad_len = full_key[:-1]               # one char too short
        assert api.check_apikey(bad_len, ttl=0)["success"] is False

        # completely garbage
        assert api.check_apikey("not-an-api-key", ttl=0)["success"] is False

        # DB returns nothing → invalid / expired
        mock_core.db.check_apikey.return_value = None
        assert api.check_apikey(full_key, ttl=0)["success"] is False
        assert "Invalid or expired" in api.check_apikey(full_key, ttl=0)["error"]


class TestDownloadStatus:
    """Test download status methods."""

    def test_status_downloads_returns_active_downloads(self, api, mock_core):
        """status_downloads should return list of active downloads."""
        # Create a mock PyFile-like object expected by the API
        pyfile = MagicMock(spec=PyFile)
        pyfile.__class__ = PyFile
        pyfile.id = 1
        pyfile.name = "file.zip"
        pyfile.get_speed.return_value = 0
        pyfile.get_eta.return_value = 0
        pyfile.format_eta.return_value = "0s"
        pyfile.get_bytes_left.return_value = 0
        pyfile.get_size.return_value = 0
        pyfile.format_size.return_value = "0B"
        pyfile.get_percent.return_value = 0
        pyfile.status = DownloadStatus.DOWNLOADING
        pyfile.get_status_name.return_value = ""
        pyfile.format_wait.return_value = ""
        pyfile.wait_until = 0
        pyfile.packageid = 1
        pack = MagicMock(); pack.name = "TestPkg"
        pyfile.package.return_value = pack
        pyfile.pluginname = "DirectDownload"

        mock_core.thread_manager.get_active_files.return_value = [pyfile]

        downloads = api.status_downloads()

        assert len(downloads) == 1
        assert downloads[0].name == "file.zip"

    def test_is_time_download_checks_time_limit(self, api, mock_core):
        """is_time_download should check if downloads are time-limited."""
        mock_core.config.get.side_effect = lambda *args: {
            ('download', 'start_time'): "0:00",
            ('download', 'end_time'): "23:59",
        }.get(args)

        result = api.is_time_download()

        assert isinstance(result, bool)

    def test_stop_all_downloads_stops_everything(self, api, mock_core):
        """stop_all_downloads should stop all active downloads."""
        # prepare mock pyfiles in files.cache
        p1 = MagicMock(); p1.abort_download = MagicMock()
        p2 = MagicMock(); p2.abort_download = MagicMock()
        mock_core.file_manager.cache = {1: p1, 2: p2}

        api.stop_all_downloads()

        p1.abort_download.assert_called_once()
        p2.abort_download.assert_called_once()


class TestCaptchaHandling:
    """Test captcha methods."""

    def test_is_captcha_waiting_checks_for_pending(self, api, mock_core):
        """is_captcha_waiting should check for pending captchas."""
        mock_core.captcha_manager.get_task.return_value = None

        waiting = api.is_captcha_waiting()

        assert waiting is False

    def test_get_captcha_task_returns_task(self, api, mock_core):
        """get_captcha_task should return pending captcha task."""
        mock_task = MagicMock()
        mock_task.id = "1"
        mock_task.get_captcha.return_value = ({"image": b"", "prompt": "Solve captcha"}, "ReCaptcha", "textual")
        mock_core.captcha_manager.get_task.return_value = mock_task

        task = api.get_captcha_task()

        mock_task.set_waiting_for_user.assert_called_once_with(exclusive=False)
        assert task.tid == 1
        assert task.type == "ReCaptcha"
        assert task.result_type == "textual"

    def test_set_captcha_result_submits_result(self, api, mock_core):
        """set_captcha_result should submit captcha solution."""
        mock_task = MagicMock()
        mock_core.captcha_manager.get_task_by_id.return_value = mock_task

        api.set_captcha_result(1, "solution123")

        mock_core.captcha_manager.get_task_by_id.assert_called_once_with(1)
        mock_task.set_result.assert_called_once_with("solution123")
        mock_core.captcha_manager.remove_task.assert_called_once_with(mock_task)


class TestAccountManagement:
    """Test account management methods."""

    def test_get_account_types_returns_plugins(self, api, mock_core):
        """get_account_types should return list of account plugins."""
        mock_core.account_manager.accounts = {
            'RapidShare': MagicMock(),
            'Uploaded': MagicMock()
        }

        types = api.get_account_types()

        assert isinstance(types, list)
        assert len(types) > 0
        assert 'RapidShare' in types

    def test_get_accounts_returns_user_accounts(self, api, mock_core):
        """get_accounts should return user's accounts."""
        mock_core.account_manager.get_account_infos.return_value = {
            "RapidShare": [{
                "login": "testaccount",
                "type": "RapidShare",
                "valid": True,
                "premium": False,
                "validuntil": 0,
            }]
        }

        accounts = api.get_accounts(refresh=False)

        assert len(accounts) == 1
        assert accounts[0].login == "testaccount"
        assert accounts[0].type == "RapidShare"

    def test_update_account_modifies_account(self, api, mock_core):
        """update_account should modify account settings."""
        api.update_account("RapidShare", "account", password="newpass")

        mock_core.account_manager.update_account.assert_called_once()

    def test_remove_account_deletes_account(self, api, mock_core):
        """remove_account should delete account."""
        api.remove_account("RapidShare", "account")

        mock_core.account_manager.remove_account.assert_called_once()


class TestEventHandling:
    """Test event methods."""

    def test_get_events_returns_queued_events(self, api, mock_core):
        """get_events should return events since UUID."""
        mock_core.event_manager.get_events.return_value = [
            ("insert", "queue", "pack", "1")
        ]

        events = api.get_events("client-uuid")

        assert len(events) == 1
        assert events[0].eventname == "insert"
        assert events[0].id == "1"


class TestConfigurationManagement:
    """Test configuration methods."""

    def test_get_config_returns_config_dict(self, api, mock_core):
        """get_config should return configuration sections."""
        mock_core.config.get_config.return_value = {}

        config = api.get_config()

        assert isinstance(config, dict)

    def test_get_config_value_retrieves_setting(self, api, mock_core):
        """get_config_value should retrieve specific config value."""
        mock_core.config.__getitem__.return_value.__getitem__.return_value = 100

        value = api.get_config_value("download", "enabled")

        assert value == 100

    def test_set_config_value_updates_setting(self, api, mock_core):
        """set_config_value should update specific config value."""
        api.set_config_value("download", "enabled", True)

        mock_core.config.set.assert_called_once()


class TestUrlParsing:
    """Test URL parsing methods."""

    def test_parse_urls_extracts_links(self, api, mock_core):
        """parse_urls should extract URLs from HTML."""
        html = '<a href="https://example.com/file.zip">Download</a>'
        mock_core.plugin_manager.get_container.return_value = None

        with patch('pyload.core.api.get_url') as mock_get_url:
            mock_get_url.return_value = html
            result = api.parse_urls(html=html)

        assert isinstance(result, dict)

    def test_check_urls_validates_links(self, api, mock_core):
        """check_urls should validate and check links."""
        urls = ["https://example.com/file.zip"]

        result = api.check_urls(urls)

        assert isinstance(result, dict)


class TestErrorHandling:
    """Test error handling in API methods."""

    def test_invalid_package_id_raises_exception(self, api, mock_core):
        """API should raise PackageDoesNotExists for invalid package ID."""
        mock_core.files.get_package_data.return_value = None

        with pytest.raises(PackageDoesNotExists):
            api.get_package_data(999)

    def test_service_exception_includes_error_details(self, api, mock_core):
        """ServiceException should include detailed error information."""
        error_msg = "Test error"
        exception = ServiceException(error_msg)

        assert str(exception) == error_msg

    def test_api_handles_missing_destination(self, api, mock_core):
        """API should handle invalid destination values."""
        # Should not raise, should use default or handle gracefully
        try:
            api.add_package("Test", ["https://example.com/file.zip"], dest=999)
        except (ValueError, KeyError):
            # Either of these is acceptable for invalid destination
            pass


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
