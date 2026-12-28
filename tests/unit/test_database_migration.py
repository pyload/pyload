import sqlite3
from unittest.mock import MagicMock

import pytest

from pyload.core.threads import database_thread
from pyload.core.threads.database_thread import DatabaseThread

PACKAGES_V5 = (
    'CREATE TABLE "packages" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL,'
    ' "folder" TEXT, "password" TEXT DEFAULT "", "site" TEXT DEFAULT "",'
    ' "queue" INTEGER DEFAULT 0 NOT NULL, "packageorder" INTEGER DEFAULT 0 NOT NULL)'
)


@pytest.fixture
def open_database(tmp_path):
    databases = []

    def _open():
        core = MagicMock()
        core.userdir = str(tmp_path)
        core._ = lambda text: text
        db = DatabaseThread(core)
        core.db = db
        db.setup()
        databases.append(db)
        return db

    yield _open
    for db in databases:
        close(db)


def close(db):
    if db.is_alive():
        db.shutdown()
        db.join(10)


@pytest.mark.parametrize("version", [3, 4, 5])
def test_packages_survive_the_upgrade(tmp_path, open_database, version):
    data = tmp_path / "data"
    data.mkdir()
    (data / "db.version").write_text(str(version))
    conn = sqlite3.connect(data / "pyload.db")
    conn.execute(PACKAGES_V5)
    conn.execute("INSERT INTO packages(name, folder, queue) VALUES('Old', 'old', 1)")
    conn.commit()
    conn.close()

    db = open_database()
    package = db.get_package(1)

    db.pyload.log.error.assert_not_called()
    assert (package.name, package.extract, package.delete_archives) == ("Old", None, None)
    assert (data / "db.version").read_text() == str(database_thread.__version__)
