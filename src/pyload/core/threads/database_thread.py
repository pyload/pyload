import inspect
import os
import queue
import shutil
import sqlite3
from threading import Event, Thread

from ... import exc_logger
from ..database import ApikeyDatabaseMethods, FileDatabaseMethods, StorageDatabaseMethods, UserDatabaseMethods
from ..utils.struct.style import style

# DATABASE VERSION
__version__ = 6


# TODO: rewrite using peewee
class DatabaseJob:
    def __init__(self, f, *args, **kwargs):
        self.done = Event()

        self.f = f
        self.args = args
        self.kwargs = kwargs

        self.result = None
        self.exception = False

        self.frame = inspect.currentframe()

    def __repr__(self):
        frame = self.frame.f_back
        output = ""

        for i in range(5):
            bn = os.path.basename(frame.f_code.co_filename)
            ln = frame.f_lineno
            cn = frame.f_code.co_name
            output += f"\t{bn}:{ln}, {cn}\n"
            frame = frame.f_back

        del frame
        del self.frame

        return f"DataBase Job {self.f.__name__}:{self.args[1:]}\n{output} Result: {self.result}"

    def process_job(self):
        try:
            self.result = self.f(*self.args, **self.kwargs)
        except Exception as exc:
            msg = f"Database Error @ {self.f.__name__} {self.args[1:]} {self.kwargs}"
            exc_logger.exception(msg)
            self.exception = exc
        finally:
            self.done.set()

    def wait(self):
        self.done.wait()


class DatabaseThread(Thread):
    subs = []
    DB_FILENAME = "pyload.db"
    VERSION_FILENAME = "db.version"

    def __init__(self, core):
        super().__init__()
        self.daemon = True
        self.pyload = core
        self._ = core._

        datadir = os.path.join(self.pyload.userdir, "data")
        os.makedirs(datadir, exist_ok=True)

        self.db_path = os.path.join(datadir, self.DB_FILENAME)
        self.version_path = os.path.join(datadir, self.VERSION_FILENAME)

        self.conn = None
        self.c = None

        self.jobs = queue.Queue()

        self.setuplock = Event()

        style.set_db(self)

        self.running = True

    def setup(self):
        self.start()
        self.setuplock.wait()

    def run(self):
        """
        main loop, which executes commands.
        """
        convert = self._check_version()  #: returns None or current version

        self.conn = sqlite3.connect(self.db_path, isolation_level=None)
        os.chmod(self.db_path, 0o600)

        self.c = self.conn.cursor()  #: compatibility

        if convert is not None:
            self._convert_db(convert)

        self._create_tables()

        self.conn.commit()

        self.setuplock.set()

        self.running = True
        while self.running:
            try:
                j = self.jobs.get(timeout=5)

                # Check for shutdown signal
                if j == "quit":
                    break

                try:
                    j.process_job()
                except Exception as exc:
                    self.core.log.error(
                        f"Database job failed: {exc}",
                        exc_info=True
                    )

            except queue.Empty:
                # Timeout occurred - check if we should exit
                if not self.running:
                    break
                # Otherwise continue - timeout is normal
                continue

            except Exception as exc:
                self.core.log.error(
                    f"DatabaseThread error: {exc}",
                    exc_info=True
                )
                # Don't crash - continue processing

        # cleanup connections
        try:
            if self.c:
                self.c.close()
        except Exception:
            pass

        try:
            if self.conn:
                self.conn.close()
        except Exception:
            pass

    @style.queue
    def shutdown(self):
        self.conn.commit()
        self.running = False
        try:
            self.jobs.put("quit", timeout=1)
        except queue.Full:
            pass

    def _check_version(self):
        """
        check db version and delete it if needed.
        """
        if not os.path.exists(self.version_path):
            with open(self.version_path, mode="w") as fp:
                fp.write(str(__version__))
            return

        with open(self.version_path) as fp:
            v = int(fp.read().strip())

        if v < __version__:
            if v < 2:
                self.pyload.log.warning(
                    self._("Database was deleted due to incompatible version.")
                )
                os.remove(self.version_path)
                backup_path = "{}.backup{}".format(*os.path.splitext(self.DB_FILENAME))
                shutil.move(self.db_path, backup_path)
            with open(self.version_path, mode="w") as fp:
                fp.write(str(__version__))
            return v

    def _convert_db(self, v):
        try:
            getattr(self, f"_convertV{v}")()
        except Exception as exc:
            self.pyload.log.error(self._("Database could NOT be converted | {}").format(str(exc)))

    # --convert scripts start

    def _convertV2(self):
        self.c.execute(
            'CREATE TABLE IF NOT EXISTS "storage" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "identifier" TEXT NOT NULL, "key" TEXT NOT NULL, "value" TEXT DEFAULT "")'
        )
        self.pyload.log.info(self._("Database was converted from v2 to v3."))
        self._convertV3()

    def _convertV3(self):
        self.c.execute(
            'CREATE TABLE IF NOT EXISTS "users" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL, "email" TEXT DEFAULT "" NOT NULL, "password" TEXT NOT NULL, "role" INTEGER DEFAULT 0 NOT NULL, "permission" INTEGER DEFAULT 0 NOT NULL, "template" TEXT DEFAULT "default" NOT NULL)'
        )
        self.pyload.log.info(self._("Database was converted from v3 to v4."))
        self._convertV4()

    def _convertV4(self):
        self.c.execute(
            'CREATE TABLE IF NOT EXISTS "apikeys" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "user_id" INTEGER NOT NULL, "name" TEXT NOT NULL, "key_hash" TEXT NOT NULL UNIQUE, "created_at" INTEGER NOT NULL, "expires_at" INTEGER, "last_used" INTEGER, FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)'
        )
        self.c.execute('CREATE INDEX IF NOT EXISTS "apikeys_user_id_index" ON apikeys(user_id)')
        self.c.execute('CREATE INDEX IF NOT EXISTS "apikeys_key_hash_index" ON apikeys(key_hash)')

        self.pyload.log.info(self._("Database was converted from v4 to v5."))
        self._convertV5()

    def _convertV5(self):
        self.c.execute('ALTER TABLE "packages" ADD COLUMN "extraction" INTEGER DEFAULT 0 NOT NULL')
        self.c.execute('ALTER TABLE "packages" ADD COLUMN "extraction_error" TEXT DEFAULT "" NOT NULL')
        self.pyload.log.info(self._("Database was converted from v5 to v6."))

    # --convert scripts end

    def _create_tables(self):
        """
        create tables for database.
        """
        self.c.execute(
            'CREATE TABLE IF NOT EXISTS "packages" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL, "folder" TEXT, "password" TEXT DEFAULT "", "site" TEXT DEFAULT "", "queue" INTEGER DEFAULT 0 NOT NULL, "packageorder" INTEGER DEFAULT 0 NOT NULL, "extraction" INTEGER DEFAULT 0 NOT NULL, "extraction_error" TEXT DEFAULT "" NOT NULL)'
        )
        self.c.execute(
            'CREATE TABLE IF NOT EXISTS "links" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "url" TEXT NOT NULL, "name" TEXT, "size" INTEGER DEFAULT 0 NOT NULL, "status" INTEGER DEFAULT 3 NOT NULL, "plugin" TEXT DEFAULT "DefaultPlugin" NOT NULL, "error" TEXT DEFAULT "", "linkorder" INTEGER DEFAULT 0 NOT NULL, "package" INTEGER DEFAULT 0 NOT NULL, FOREIGN KEY(package) REFERENCES packages(id))'
        )
        self.c.execute('CREATE INDEX IF NOT EXISTS "p_id_index" ON links(package)')
        self.c.execute(
            'CREATE TABLE IF NOT EXISTS "storage" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "identifier" TEXT NOT NULL, "key" TEXT NOT NULL, "value" TEXT DEFAULT "")'
        )
        self.c.execute(
            'CREATE TABLE IF NOT EXISTS "users" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL, "email" TEXT DEFAULT "" NOT NULL, "password" TEXT NOT NULL, "role" INTEGER DEFAULT 0 NOT NULL, "permission" INTEGER DEFAULT 0 NOT NULL, "template" TEXT DEFAULT "default" NOT NULL)'
        )
        self.c.execute(
            'CREATE TABLE IF NOT EXISTS "apikeys" ("id" INTEGER PRIMARY KEY, "user_id" INTEGER NOT NULL, "name" TEXT NOT NULL, "key_hash" TEXT NOT NULL UNIQUE, "created_at" INTEGER NOT NULL, "expires_at" INTEGER, "last_used" INTEGER, FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)'
        )
        self.c.execute('CREATE INDEX IF NOT EXISTS "apikeys_userid_index" ON apikeys(user_id)')

        self.c.execute(
            'CREATE VIEW IF NOT EXISTS "pstats" AS \
        SELECT p.id AS id, SUM(l.size) AS sizetotal, COUNT(l.id) AS linkstotal, linksdone, sizedone\
        FROM packages p JOIN links l ON p.id = l.package LEFT OUTER JOIN\
        (SELECT p.id AS id, COUNT(*) AS linksdone, SUM(l.size) AS sizedone \
        FROM packages p JOIN links l ON p.id = l.package AND l.status in (0,4,13) GROUP BY p.id) s ON s.id = p.id \
        GROUP BY p.id'
        )

        # try to lower ids
        self.c.execute("SELECT max(id) FROM LINKS")
        fid = self.c.fetchone()[0]
        if fid:
            fid = int(fid)
        else:
            fid = 0
        self.c.execute("UPDATE SQLITE_SEQUENCE SET seq=? WHERE name=?", (fid, "links"))

        self.c.execute("SELECT max(id) FROM packages")
        pid = self.c.fetchone()[0]
        if pid:
            pid = int(pid)
        else:
            pid = 0
        self.c.execute(
            "UPDATE SQLITE_SEQUENCE SET seq=? WHERE name=?", (pid, "packages")
        )

        # set unfinished links as aborted
        self.c.execute("UPDATE links SET status=9 WHERE status NOT IN (0, 1, 4, 6, 8, 9)")

        # an interrupted extraction is still in the queue of ExtractArchive
        self.c.execute("UPDATE packages SET extraction=1 WHERE extraction=2")

        self.c.execute("VACUUM")

    def create_cursor(self):
        return self.conn.cursor()

    @style.async_
    def commit(self):
        self.conn.commit()

    @style.queue
    def sync_save(self):
        self.conn.commit()

    @style.async_
    def rollback(self):
        self.conn.rollback()

    def async_(self, f, *args, **kwargs):
        """
        Asynchronously executes a database job.

        Wraps the provided function in a DatabaseJob and adds it to the execution queue.
        Returns immediately without blocking the calling thread or waiting for the job
        to complete.

        Args:
            f (callable): The function or method to execute in the database thread.
            *args: Positional arguments to pass to the function.
            **kwargs: Keyword arguments to pass to the function.

        Returns:
            None: does not return any value
        """
        args = (self,) + args
        job = DatabaseJob(f, *args, **kwargs)
        self.jobs.put(job)

    def queue(self, f, *args, **kwargs):
        """
        Synchronously executes a database job and retrieves the result.

        Wraps the provided function in a DatabaseJob, adds it to the execution queue,
        and blocks the calling thread until the database thread finishes processing it.

        Args:
            f (callable): The function or method to execute in the database thread.
            *args: Positional arguments to pass to the function.
            **kwargs: Keyword arguments to pass to the function.

        Returns:
            Any: The result returned by the executed function `f`.
        """
        args = (self,) + args
        job = DatabaseJob(f, *args, **kwargs)
        self.jobs.put(job)
        job.wait()
        return job.result

    @classmethod
    def register_sub(cls, klass):
        cls.subs.append(klass)

    @classmethod
    def unregister_sub(cls, klass):
        cls.subs.remove(klass)

    def __getattr__(self, attr):
        for sub in DatabaseThread.subs:
            if hasattr(sub, attr):
                return getattr(sub, attr)

        raise AttributeError(
            f"'{self.__class__.__name__}' object has no attribute '{attr}'"
        )

DatabaseThread.register_sub(FileDatabaseMethods)
DatabaseThread.register_sub(UserDatabaseMethods)
DatabaseThread.register_sub(StorageDatabaseMethods)
DatabaseThread.register_sub(ApikeyDatabaseMethods)
