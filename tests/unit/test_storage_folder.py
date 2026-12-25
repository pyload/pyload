import os
import subprocess
import sys

from pyload.core.utils import fs


def test_free_space_of_missing_folder_uses_nearest_parent(tmp_path):
    missing = tmp_path / "missing" / "folder"

    assert fs.free_space(str(missing)) > 0
    assert not missing.exists()


def test_startup_survives_unusable_storage_folder(tmp_path):
    # a folder can't be created below a regular file, not even by root
    blocker = tmp_path / "file"
    blocker.write_text("")
    storage_folder = os.path.join(blocker, "downloads")

    # run in a new process, since Core changes process-wide state
    code = (
        "import sys\n"
        "from pyload.core import Core\n"
        "core = Core(sys.argv[1], sys.argv[2], sys.argv[3], debug=None, reset=False, dry=False)\n"
        "print('folder:', core.config.get('general', 'storage_folder'))\n"
        "print('free:', core.api.free_space())\n"
        "import os; sys.stdout.flush(); os._exit(0)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, tmp_path / "user", tmp_path / "tmp", storage_folder],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    # the setting is kept, so a folder that comes back is used again
    assert f"folder: {storage_folder}" in result.stdout
    assert "free: 0" not in result.stdout
