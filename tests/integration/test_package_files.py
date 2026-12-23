"""
Deleting files along with packages, the extraction status and the status codes of
rejected calls, all through the HTTP API and with real files.
"""
import os
import threading
import time
import zipfile

import pytest

from pyload.core.datatypes.enums import ExtractionStatus
from pyload.plugins.addons.ExtractArchive import ExtractArchive
from pyload.plugins.extractors.UnZip import UnZip

API_KEY_HEADER = "X-API-Key"


@pytest.fixture
def storage(pyload_core, tmp_path):
    folder = tmp_path / "downloads"
    folder.mkdir()
    previous = pyload_core.config.get("general", "storage_folder")
    pyload_core.config.set("general", "storage_folder", str(folder))
    yield folder
    pyload_core.config.set("general", "storage_folder", previous)


@pytest.fixture
def call(resilient_client, api_key):
    def _call(function, **body):
        return resilient_client.post(
            f"/api/{function}", json=body, headers={API_KEY_HEADER: api_key}
        )

    return _call


@pytest.fixture
def read(resilient_client, api_key):
    def _read(function, **params):
        return resilient_client.get(
            f"/api/{function}", query_string=params, headers={API_KEY_HEADER: api_key}
        )

    return _read


@pytest.fixture
def add(call, storage, pyload_core):
    """Add packages to the collector, where nothing is downloaded."""
    added = []

    def _add(name, *files, folder=None):
        links = [f"https://localhost/{file}" for file in files or ["file.bin"]]
        pid = call("add_package", name=name, links=links, dest=0).json
        added.append(pid)
        package = pyload_core.files.get_package(pid)
        if folder is not None:
            package._folder = folder
            package.sync()
        path = storage / package.folder
        path.mkdir(parents=True, exist_ok=True)
        (path / "file.bin").write_text("data")
        return pid, path

    yield _add
    call("delete_packages", package_ids=added)


class TestDeleteFiles:
    def test_files_are_kept_by_default(self, call, read, add):
        pid, folder = add("Kept")

        assert call("delete_packages", package_ids=[pid]).status_code == 200

        assert (folder / "file.bin").exists()
        assert read("get_package_data", package_id=pid).status_code == 404

    @pytest.mark.parametrize("function", ["delete_packages", "deletePackages"])
    def test_folder_is_deleted_with_its_content(self, call, read, add, storage, function):
        pid, folder = add("Gone")
        (folder / "extracted" / "sub").mkdir(parents=True)
        (folder / "extracted" / "sub" / "movie.mkv").write_text("data")
        _, other = add("Other")

        response = call(function, package_ids=[pid], delete_files=True)

        assert response.status_code == 200
        assert os.listdir(storage) == [other.name]
        assert read("get_package_data", package_id=pid).status_code == 404

    def test_unknown_package_and_missing_folder_are_no_error(self, call, add):
        pid, folder = add("Never downloaded")
        (folder / "file.bin").unlink()
        folder.rmdir()

        response = call("delete_packages", package_ids=[pid, 999999], delete_files=True)

        assert response.status_code == 200

    @pytest.mark.parametrize("other_folder", ["shared", os.path.join("shared", "inside"), os.path.join("shared", "..")])
    def test_folder_used_by_another_package(self, call, read, add, storage, other_folder):
        pid, folder = add("Shared", folder="shared")
        other, _ = add("Other", folder=other_folder)

        response = call("delete_packages", package_ids=[pid], delete_files=True)

        if other_folder.endswith(".."):
            # Files directly in the download folder are not in the package folder
            assert response.status_code == 200
            assert (storage / "file.bin").exists()
            return
        assert response.status_code == 409
        assert str(other) in response.json["error"]
        assert (folder / "file.bin").exists()
        assert read("get_package_data", package_id=pid).status_code == 200

        # Both together are fine
        response = call("delete_packages", package_ids=[pid, other], delete_files=True)
        assert response.status_code == 200
        assert not folder.exists()

    def test_folder_inside_the_folder_of_another_package(self, call, add):
        add("Parent", folder="parent")
        pid, folder = add("Child", folder=os.path.join("parent", "child"))

        response = call("delete_packages", package_ids=[pid], delete_files=True)

        assert response.status_code == 409
        assert (folder / "file.bin").exists()

    @pytest.mark.parametrize("folder", ["", ".", "..", os.path.join("..", "outside")])
    def test_folder_that_is_not_below_the_download_folder(self, call, add, folder):
        pid, path = add("Unsafe", folder=folder)

        response = call("delete_packages", package_ids=[pid], delete_files=True)

        assert response.status_code == 409
        assert (path / "file.bin").exists()

    @pytest.mark.parametrize("inside", [True, False])
    def test_symlinked_folder(self, call, add, storage, tmp_path, inside):
        target = (storage if inside else tmp_path) / "target"
        target.mkdir()
        try:
            (storage / "link").symlink_to(target, target_is_directory=True)
        except OSError:
            pytest.skip("No permission to create symlinks")
        pid, _ = add("Link", folder="link")

        response = call("delete_packages", package_ids=[pid], delete_files=True)

        assert response.status_code == 409
        assert (target / "file.bin").exists()

    def test_nothing_is_deleted_if_one_package_is_refused(self, call, read, add):
        good, good_folder = add("Good")
        bad, _ = add("Bad", folder="")

        response = call("delete_packages", package_ids=[good, bad], delete_files=True)

        assert response.status_code == 409
        assert (good_folder / "file.bin").exists()
        assert read("get_package_data", package_id=good).status_code == 200

    def test_package_being_extracted(self, call, add, pyload_core):
        pid, folder = add("Busy")
        pyload_core.files.start_package_extraction(pid)

        response = call("delete_packages", package_ids=[pid], delete_files=True)

        assert response.status_code == 409
        assert (folder / "file.bin").exists()

        pyload_core.files.set_package_extraction(pid, ExtractionStatus.EXTRACTED)
        response = call("delete_packages", package_ids=[pid], delete_files=True)
        assert response.status_code == 200
        assert not folder.exists()

    def test_failed_deletion_can_be_repeated(self, call, read, add, monkeypatch):
        pid, folder = add("Locked")

        def fail(path):
            raise PermissionError("in use")

        with monkeypatch.context() as patch:
            patch.setattr("pyload.core.managers.file_manager.shutil.rmtree", fail)
            response = call("delete_packages", package_ids=[pid], delete_files=True)
        assert response.status_code == 409
        assert read("get_package_data", package_id=pid).status_code == 200

        response = call("delete_packages", package_ids=[pid], delete_files=True)
        assert response.status_code == 200
        assert not folder.exists()

    def test_text_is_not_taken_for_true(self, call, add):
        pid, folder = add("Text")

        response = call("delete_packages", package_ids=[pid], delete_files="false")

        assert response.status_code == 500
        assert (folder / "file.bin").exists()

    def test_extraction_does_not_start_during_the_deletion(self, call, add, pyload_core, monkeypatch):
        pid, _ = add("Race")
        started = []
        threads = []

        def rmtree(path):
            thread = threading.Thread(
                target=lambda: started.append(
                    pyload_core.files.start_package_extraction(pid)
                )
            )
            threads.append(thread)
            thread.start()
            thread.join(0.3)
            assert not started

        monkeypatch.setattr("pyload.core.managers.file_manager.shutil.rmtree", rmtree)
        response = call("delete_packages", package_ids=[pid], delete_files=True)
        threads[0].join(5)

        assert response.status_code == 200
        assert started == [None]


def write_zip(path, damaged=False):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("movie.mkv", "x" * 1000)
    if damaged:
        path.write_bytes(path.read_bytes().replace(b"xxxx", b"yyyy", 1))


class TestExtractionStatus:
    @pytest.fixture
    def addon(self, pyload_core, storage, tmp_path):
        addon = ExtractArchive(pyload_core, pyload_core.addon_manager)
        addon.extractors = [UnZip]
        addon.config.set("passwordfile", str(tmp_path / "passwords.txt"))
        addon.config.set("deltotrash", False)
        yield addon
        pyload_core.addon_manager.remove_event("package_deleted", addon.package_deleted)

    @pytest.fixture
    def extract(self, addon, pyload_core, read):
        def _extract(pid):
            addon.package_finished(pyload_core.files.get_package(pid))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                package = read("get_package_data", package_id=pid).json
                if package["extraction"] > ExtractionStatus.EXTRACTING:
                    while addon.extracting:
                        time.sleep(0.01)
                    return package
                time.sleep(0.05)
            raise AssertionError(f"Still {package['extraction']}")

        return _extract

    def test_new_package(self, add, read):
        pid, _ = add("New")

        for function in ("get_packages_data", "get_packages_info"):
            package = read(function, package_ids=pid).json[0]
            assert (package["extraction"], package["extraction_error"]) == (0, "")
        for function in ("getCollector", "getCollectorData"):
            package = next(x for x in read(function).json if x["pid"] == pid)
            assert (package["extraction"], package["extraction_error"]) == (0, "")

    def test_extracted(self, add, extract):
        pid, folder = add("Works", "movie.zip")
        write_zip(folder / "movie.zip")

        package = extract(pid)

        assert package["extraction"] == ExtractionStatus.EXTRACTED
        assert package["extraction_error"] == ""
        assert (folder / "movie.mkv").exists()

    def test_failed_with_reason(self, add, extract, read):
        pid, folder = add("Damaged", "movie.zip")
        write_zip(folder / "movie.zip", damaged=True)

        package = extract(pid)

        assert package["extraction"] == ExtractionStatus.FAILED
        assert package["extraction_error"].startswith("movie.zip: ")
        listed = next(x for x in read("getCollectorData").json if x["pid"] == pid)
        assert listed["extraction_error"] == package["extraction_error"]

    def test_nothing_to_extract(self, add, extract):
        pid, _ = add("Plain", "file.bin")

        assert extract(pid)["extraction"] == ExtractionStatus.SKIPPED

    def test_unexpected_error_does_not_block_other_packages(
        self, add, extract, addon, monkeypatch
    ):
        pid, folder = add("Crash", "movie.zip")
        write_zip(folder / "movie.zip")

        def fail(path):
            raise PermissionError("no access")

        with monkeypatch.context() as patch:
            patch.setattr(addon, "set_permissions", fail)
            package = extract(pid)
        assert package["extraction"] == ExtractionStatus.FAILED
        assert "no access" in package["extraction_error"]

        pid, folder = add("Next", "movie.zip")
        write_zip(folder / "movie.zip")
        assert extract(pid)["extraction"] == ExtractionStatus.EXTRACTED

    def test_restart_resets_the_status(self, add, call, read, pyload_core):
        pid, _ = add("Again")
        fid = read("get_package_data", package_id=pid).json["links"][0]["fid"]

        for function, body in (
            ("restart_packages", {"package_ids": [pid]}),
            ("restart_files", {"file_ids": [fid]}),
        ):
            pyload_core.files.set_package_extraction(pid, ExtractionStatus.FAILED, "CRC")
            assert call(function, **body).status_code == 200
            package = read("get_package_data", package_id=pid).json
            assert (package["extraction"], package["extraction_error"]) == (0, "")

    def test_status_survives_moving_the_package(self, add, call, read, pyload_core):
        pid, _ = add("Moved")
        pyload_core.files.set_package_extraction(pid, ExtractionStatus.FAILED, "CRC")

        call("move_package", package_id=pid, destination=0)

        package = read("get_package_data", package_id=pid).json
        assert (package["extraction"], package["extraction_error"]) == (4, "CRC")


class TestStatusCodes:
    @pytest.mark.parametrize("function", ["get_package_data", "getPackageInfo"])
    def test_unknown_package(self, read, function):
        response = read(function, package_id=999999)

        assert response.status_code == 404
        assert "999999" in response.json["error"]

    def test_unknown_package_is_not_changed(self, call):
        response = call("set_package_data", package_id=999999, data={"password": "x"})

        assert response.status_code == 404

    def test_unknown_file(self, read):
        assert read("get_file_data", file_id=999999).status_code == 404

    @pytest.mark.parametrize(
        "category, option, value",
        [
            ("webui", "theme", "modern\nevil"),
            ("webui", "port", "no number"),
            ("general", "storage_folder", None),
        ],
    )
    def test_rejected_setting(self, call, pyload_core, category, option, value):
        if option == "storage_folder":
            value = os.path.join(pyload_core.userdir, "downloads")
        before = pyload_core.config.get(category, option)

        response = call("set_config_value", category=category, option=option, value=value)

        assert response.status_code == 400
        assert option in response.json["error"]
        assert pyload_core.config.get(category, option) == before

    def test_accepted_setting(self, call, pyload_core):
        before = pyload_core.config.get("download", "max_downloads")

        response = call(
            "set_config_value", category="download", option="max_downloads", value=before
        )

        assert response.status_code == 200
