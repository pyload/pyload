import os
from builtins import NameError

from pyload.core.datatypes.enums import ExtractionStatus
from pyload.core.utils.fs import free_space, safename
from pyload.core.utils.purge import uniquify

from ..base.addon import BaseAddon, expose, threaded
from ..base.extractor import ArchiveError, CRCError, PasswordError
from ..helpers import exists

try:
    import send2trash
except ImportError:
    pass


class ArchiveQueue:
    def __init__(self, plugin, storage):
        self.plugin = plugin
        self.storage = storage
        self.length = 0

    def __len__(self):
        return self.length

    def get(self):
        return self.plugin.db.retrieve(self.storage, default=[])

    def set(self, value):
        self.length = len(value)
        return self.plugin.db.store(self.storage, value)

    def delete(self):
        self.length = 0
        return self.plugin.db.delete(self.storage)

    def add(self, item):
        queue = self.get()
        if item not in queue:
            return self.set(queue + [item])
        else:
            return True

    def remove(self, item):
        queue = self.get()
        try:
            queue.remove(item)

        except ValueError:
            pass

        if not queue:
            return self.delete()

        return self.set(queue)


class ExtractArchive(BaseAddon):
    __name__ = "ExtractArchive"
    __type__ = "addon"
    __version__ = "1.76"
    __status__ = "testing"

    __config__ = [
        ("enabled", "bool", "Activated", False),
        ("fullpath", "bool", "Extract with full paths", True),
        ("overwrite", "bool", "Overwrite files", False),
        ("keepbroken", "bool", "Try to extract broken archives", False),
        ("repair", "bool", "Repair broken archives (RAR required)", False),
        ("usepasswordfile", "bool", "Use password file", True),
        ("passwordfile", "file", "Password file", "passwords.txt"),
        ("delete", "bool", "Delete archive after extraction", True),
        ("deltotrash", "bool", "Move to trash instead delete", True),
        ("subfolder", "bool", "Create subfolder for each package", False),
        ("destination", "folder", "Extract files to folder", ""),
        (
            "extensions",
            "str",
            "Extract archives ending with extension",
            "001,7z,bz2,bzip2,gz,gzip,lha,lzh,lzma,rar,tar,taz,tbz,tbz2,tgz,xar,xz,z,zip",
        ),
        (
            "excludefiles",
            "str",
            "Don't extract the following files",
            "*.nfo,*.DS_Store,index.dat,thumb.db",
        ),
        ("recursive", "bool", "Extract archives in archives", True),
        ("max_depth", "int", "Maximum levels of nested archives to extract", 5),
        ("max_extracted_size", "int", "Maximum extracted size per package in MiB (0 for unlimited)", 0),
        ("waitall", "bool", "Run after all downloads was processed", False),
        ("priority", "int", "Process priority", 0),
    ]

    __description__ = """Extract different kind of archives"""
    __license__ = "GPLv3"
    __authors__ = [
        ("Walter Purcaro", "vuolter@gmail.com"),
        ("Immenz", "immenz@gmx.net"),
        ("GammaC0de", "nitzo2001[AT]yahoo[DOT]com"),
    ]

    def init(self):
        self.event_map = {
            "all_downloads_processed": "all_downloads_processed",
            "package_deleted": "package_deleted",
        }

        self.queue = ArchiveQueue(self, "Queue")

        self.extracting = False
        self.extracted = 0
        self.last_package = False
        self.extractors = []
        self.passwords = []
        self.repair = False
        self.current_package = None

    def activate(self):
        for p in ("HjSplit", "UnRar", "SevenZip", "UnZip", "UnTar"):
            try:
                klass = self.pyload.plugin_manager.load_class("extractor", p)
                if klass.find():
                    self.extractors.append(klass)
                if klass.REPAIR:
                    self.repair = self.config.get("repair")

            except OSError as exc:
                if exc.errno == 2:
                    self.log_warning(self._("No {} installed").format(p))
                else:
                    self.log_warning(self._("Could not activate: {}").format(p), exc)

            except Exception as exc:
                self.log_warning(self._("Could not activate: {}").format(p), exc)

        if self.extractors:
            self.log_debug(
                *[
                    "Found {} {}".format(Extractor.__name__, Extractor.VERSION)
                    for Extractor in self.extractors
                ]
            )
            self.extract_queued()  #: Resume unfinished extractions
        else:
            self.log_info(self._("No Extract plugins activated"))

    @threaded
    def extract_queued(self, thread):
        # NOTE: doing the check here for safety (called by core_ready)
        if self.extracting:
            return

        self.extracting = True

        packages = self.queue.get()
        while packages:
            try:
                if self.extract(packages, thread):
                    self.extracted += 1

            except Exception as exc:
                if self.current_package is None:
                    self.extracting = False
                    raise

                #: Do not let one package block all others
                self.log_error(exc)
                self.pyload.files.set_package_extraction(
                    self.current_package, ExtractionStatus.FAILED, str(exc)
                )
                self.queue.remove(self.current_package)

            if self.last_package and len(self.queue) == 0:  #: last_package is set by all_downloads_processed()
                self.last_package = False
                if self.extracted:
                    self.extracted = 0
                    self.m.dispatch_event("all_archives_extracted")
                self.m.dispatch_event("all_archives_processed")

            packages = self.queue.get()  #: Check for packages added during extraction

        self.extracting = False

    @expose
    def extract_package(self, *ids):
        """
        Extract packages with given id.
        """
        for id in ids:
            self.add_to_queue(id)
        if not self.config.get("waitall") and not self.extracting:
            self.extract_queued()

    def add_to_queue(self, pid):
        self.queue.add(pid)
        self.pyload.files.set_package_extraction(pid, ExtractionStatus.QUEUED)

    def package_deleted(self, pid):
        self.queue.remove(pid)

    def package_finished(self, pypack):
        self.add_to_queue(pypack.id)
        if not self.config.get("waitall") and not self.extracting:
            self.extract_queued()

    def all_downloads_processed(self):
        self.last_package = True
        if self.config.get("waitall") and not self.extracting:
            self.extract_queued()

    @expose
    def extract(
        self, package_ids, thread=None
    ):  # TODO: Use pypack, not pid to improve method usability
        self.current_package = None

        if not package_ids:
            return False

        extracted = []
        failed = []

        def to_list(value):
            return value.replace(" ", "").replace(",", "|").replace(";", "|").split("|")

        destination = self.config.get("destination")
        subfolder = self.config.get("subfolder")
        fullpath = self.config.get("fullpath")
        overwrite = self.config.get("overwrite")
        priority = self.config.get("priority")
        recursive = self.config.get("recursive")
        keepbroken = self.config.get("keepbroken")

        max_depth = self.config.get("max_depth", 0)

        max_extracted_size_bytes = self.config.get("max_extracted_size", 0) * 1024 * 1024

        extensions = [
            x.lstrip(".").lower() for x in to_list(self.config.get("extensions"))
        ]
        excludefiles = to_list(self.config.get("excludefiles"))

        if extensions:
            self.log_debug(f"Use for extensions: .{'|.'.join(extensions)}")

        #: Reload from txt file
        self.reload_passwords()

        dl_folder = self.pyload.config.get("general", "storage_folder")

        #: Iterate packages -> extractors -> targets
        for package_id in package_ids:
            self.current_package = package_id
            pypack = self.pyload.files.start_package_extraction(package_id)

            if not pypack:
                self.queue.remove(package_id)
                continue

            self.log_info(self._("Check package: {}").format(pypack.name))

            pack_dl_folder = os.path.join(
                dl_folder, pypack.folder, ""
            )  #: Force trailing slash

            #: Determine output folder
            extract_folder = os.path.join(
                pack_dl_folder, destination, ""
            )  #: Force trailing slash

            if subfolder:
                extract_folder = os.path.join(
                    extract_folder,
                    pypack.folder or safename(pypack.name.replace("http://", "")),
                )

            if not exists(extract_folder):
                os.makedirs(extract_folder)

                if subfolder:
                    self.set_permissions(extract_folder)

            matched = False
            success = True
            errors = []
            aggregate_extracted_bytes = 0
            processed_archives = set()
            files_ids = list(
                {
                    fdata["name"]: (
                        fdata["id"],
                        (os.path.join(pack_dl_folder, fdata["name"])),
                        extract_folder,
                    )
                    for fdata in pypack.get_children().values()
                }.values()
            )  #: Remove duplicates

            #: Check as long there are unseen files
            current_depth = 0
            while files_ids:
                if current_depth > max_depth:
                    self.log_warning(
                        self._("Maximum recursion depth ({}) reached, stopping recursive extraction").format(max_depth)
                    )
                    break

                new_files_ids = []

                if extensions:  #: Include only specified archive types
                    files_ids = [
                        file_id
                        for file_id in files_ids
                        if any(
                            [
                                Extractor.archivetype(file_id[1]) in extensions
                                for Extractor in self.extractors
                            ]
                        )
                    ]

                #: Sort by filename to ensure (or at least try) that a multi-volume archive is targeted by its first part
                #: This is important because, for example, UnRar ignores preceding parts in listing mode
                files_ids.sort(key=lambda file_id: file_id[1])

                for Extractor in self.extractors:
                    targets = Extractor.get_targets(files_ids)
                    if targets:
                        self.log_debug(
                            "Targets for {}: {}".format(Extractor.__name__, targets)
                        )
                        matched = True

                        for fid, fname, fout in targets:
                            if not exists(fname):
                                self.log_debug(fname, "File not found")
                                continue

                            real_fname = os.path.realpath(fname)
                            if real_fname in processed_archives:
                                self.log_warning(
                                    self._("Skipping already processed archive: {}").format(real_fname)
                                )
                                continue
                            processed_archives.add(real_fname)

                            name = os.path.basename(fname)
                            self.log_info(name, self._("Extract to: {}").format(fout))
                            try:
                                pyfile = self.pyload.files.get_file(fid)
                                archive = Extractor(
                                    pyfile,
                                    fname,
                                    fout,
                                    fullpath,
                                    overwrite,
                                    excludefiles,
                                    priority,
                                    keepbroken,
                                )

                                thread.add_active(pyfile)
                                archive.init()

                                #: Save for removal from file processing list, which happens after deletion.
                                #: So archive.chunks() would just return an empty list.
                                chunks = archive.chunks()

                                try:
                                    new_files = self._extract(
                                        pyfile, archive, pypack.password
                                    )

                                finally:
                                    pyfile.set_progress(100)
                                    thread.finish_file(pyfile)

                            except Exception as exc:
                                self.log_error(name, exc)
                                errors.append(f"{name}: {exc}")
                                success = False
                                continue

                            #: Remove processed file and related multi-parts from list
                            files_ids = [
                                (_fid, _fname, _fout)
                                for _fid, _fname, _fout in files_ids
                                if _fname not in chunks
                            ]
                            self.log_debug(f"Extracted files: {new_files}")

                            for filename in new_files:
                                if os.path.isfile(filename):
                                    try:
                                        aggregate_extracted_bytes += os.path.getsize(filename)
                                    except OSError:
                                        pass

                            if (
                                max_extracted_size_bytes > 0
                                and aggregate_extracted_bytes > max_extracted_size_bytes
                            ):
                                self.log_error(
                                    name,
                                    self._("Aggregate extracted size ({} bytes) exceeded quota ({} bytes)").format(
                                        aggregate_extracted_bytes, max_extracted_size_bytes
                                    )
                                )
                                reason = self._("Maximum extracted size exceeded")
                                errors.append(f"{name}: {reason}")
                                success = False
                                break

                            new_folders = []
                            for _f in new_files:
                                _d = os.path.dirname(_f)
                                while extract_folder in _d:
                                    if _d not in new_folders:
                                        new_folders.append(_d)
                                    _d = os.path.dirname(_d)

                            for foldername in new_folders:
                                self.set_permissions(foldername)

                            for filename in new_files:
                                self.set_permissions(filename)

                            for filename in new_files:
                                if not exists(filename):
                                    self.log_debug(f"New file {filename} does not exists")
                                    continue

                                if recursive and os.path.isfile(filename):
                                    if current_depth + 1 > max_depth:
                                        self.log_warning(
                                            self._("Skipping nested archive '{}': maximum recursion depth ({}) reached").format(
                                                os.path.basename(filename), max_depth
                                            )
                                        )
                                    else:
                                        new_files_ids.append(
                                            (fid, filename, os.path.dirname(filename))
                                        )  #: Append as new target

                            self.m.dispatch_event("archive_extracted", pyfile, archive)

                files_ids = new_files_ids  #: Also check extracted files
                if files_ids:
                    current_depth += 1

            if matched:
                if success:
                    #: Delete empty pack folder if extract_folder resides outside download folder
                    if self.config.get("delete") and self.pyload.config.get(
                        "general", "folder_per_package"
                    ):
                        if not extract_folder.startswith(pack_dl_folder):
                            if len(os.listdir(pack_dl_folder)) == 0:
                                try:
                                    os.rmdir(pack_dl_folder)
                                    self.log_debug(
                                        "Successfully deleted pack folder {}".format(
                                            pack_dl_folder
                                        )
                                    )

                                except OSError:
                                    self.log_warning(
                                        "Unable to delete pack folder {}".format(
                                            pack_dl_folder
                                        )
                                    )

                            else:
                                self.log_warning(
                                    "Not deleting pack folder {}, folder not empty".format(
                                        pack_dl_folder
                                    )
                                )

                    extracted.append(package_id)
                    self.pyload.files.set_package_extraction(
                        package_id, ExtractionStatus.EXTRACTED
                    )
                    self.m.dispatch_event("package_extracted", pypack)

                else:
                    failed.append(package_id)
                    self.pyload.files.set_package_extraction(
                        package_id, ExtractionStatus.FAILED, "\n".join(errors)
                    )
                    self.m.dispatch_event("package_extract_failed", pypack)

            else:
                self.log_info(self._("No files found to extract"))
                self.pyload.files.set_package_extraction(
                    package_id, ExtractionStatus.SKIPPED
                )

            if not matched or not success and subfolder:
                try:
                    os.rmdir(extract_folder)

                except OSError:
                    pass

            self.queue.remove(package_id)

            self.m.dispatch_event("archive_processed", pypack)

        return True if extracted else False

    def _extract(self, pyfile, archive, password):
        name = os.path.basename(archive.filename)

        pyfile.set_status("processing")

        avail_space = free_space(archive.dest)
        if avail_space is not None:
            min_free = self.pyload.config.get("general", "min_free_space") * 1024 * 1024
            if avail_space < min_free:
                raise ArchiveError(
                    self._("Not enough free space on device: {} bytes available, {} bytes required").format(
                        avail_space, min_free
                    )
                )

        encrypted = False
        try:
            self.log_debug(f"Password: {password or None}")
            passwords = (
                uniquify([password] + self.get_passwords(False))
                if self.config.get("usepasswordfile")
                else [password]
            )

            for pw in passwords:
                try:
                    pyfile.set_custom_status(self._("archive testing"))
                    pyfile.set_progress(0)
                    self.log_debug("Verifying using password: {}".format(pw or "None"))
                    archive.verify_password(pw)
                    pyfile.set_progress(100)

                except PasswordError:
                    if not encrypted:
                        self.log_info(name, self._("Password protected"))
                        encrypted = True
                    self.log_debug("Password was wrong")

                except CRCError as exc:
                    self.log_debug(name, exc)
                    self.log_info(name, self._("CRC Error"))

                    if not self.repair:
                        raise CRCError("Archive damaged")

                    else:
                        self.log_warning(name, self._("Repairing..."))
                        pyfile.set_custom_status(self._("archive repairing"))
                        pyfile.set_progress(0)
                        repaired = archive.repair()
                        pyfile.set_progress(100)

                        if not repaired and not self.config.get("keepbroken"):
                            raise CRCError("Archive damaged")

                        else:
                            self.add_password(pw)
                            password = pw
                            break

                except ArchiveError as exc:
                    raise ArchiveError(exc)

                else:
                    self.add_password(pw)
                    password = pw
                    self.log_debug("Password Correct")
                    break

            else:
                if encrypted:
                    raise PasswordError

            pyfile.set_custom_status(self._("archive extracting"))

            pyfile.set_progress(0)
            self.log_debug(
                "Extracting using password: {}".format(password or "None")
            )
            archive.extract(password)
            pyfile.set_progress(100)

            pyfile.set_status("processing")

            extracted_files = archive.files or archive.list(password)

            delfiles = archive.chunks()
            self.log_debug("Would delete: " + ", ".join(delfiles))

            if self.config.get("delete"):
                self.log_info(self._("Deleting {} files").format(len(delfiles)))

                deltotrash = self.config.get("deltotrash")
                for f in delfiles:
                    file = os.fsdecode(f)
                    if not exists(file):
                        continue

                    if not deltotrash:
                        os.remove(file)

                    else:
                        try:
                            send2trash.send2trash(file)

                        except NameError:
                            self.log_warning(
                                self._("Unable to move {} to trash").format(
                                    os.path.basename(f)
                                ),
                                self._("Send2Trash lib not installed"),
                            )

                        except Exception as exc:
                            self.log_warning(
                                self._("Unable to move {} to trash").format(
                                    os.path.basename(f)
                                ),
                                exc,
                            )

                        else:
                            self.log_info(
                                self._("Moved {} to trash").format(os.path.basename(f))
                            )

            self.log_info(name, self._("Extracting finished"))

            return extracted_files

        except PasswordError:
            reason = self._("Wrong password" if password else "No password found")
            self.log_error(name, reason)

        except CRCError as exc:
            reason = self._("CRC mismatch")
            self.log_error(name, reason, exc)

        except ArchiveError as exc:
            reason = self._("Archive error") + f" | {exc}"
            self.log_error(name, self._("Archive error"), exc)

        except Exception as exc:
            reason = self._("Unknown error") + f" | {exc}"
            self.log_error(name, self._("Unknown error"), exc)

        self.m.dispatch_event("archive_extract_failed", pyfile, archive)

        raise Exception(reason)

    def get_passwords(self, reload=True):
        """
        List of saved passwords.
        """
        if reload:
            self.reload_passwords()

        return self.passwords

    def reload_passwords(self):
        try:
            passwords = []

            file = os.fsdecode(self.config.get("passwordfile"))
            with open(file, encoding="utf-8-sig") as fp:
                for pw in fp.read().splitlines():
                    passwords.append(pw)

        except IOError as exc:
            if exc.errno == 2:
                fp = open(file, mode="w", encoding="utf-8-sig")
                fp.close()

            else:
                self.log_error(exc)

        else:
            self.passwords = passwords

    @expose
    def add_password(self, password):
        """
        Adds a password to saved list.
        """
        try:
            self.passwords = uniquify([password] + self.passwords)

            file = os.fsdecode(self.config.get("passwordfile"))
            with open(file, mode="w", encoding="utf-8-sig") as fp:
                for pw in self.passwords:
                    fp.write(pw + "\n")

        except IOError as exc:
            self.log_error(exc)
