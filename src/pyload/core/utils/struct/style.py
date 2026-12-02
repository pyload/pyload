

"""
Database method dispatch decorators.
"""


class style:
    """
    Decorator container for database method dispatching.
    """

    db = None

    @classmethod
    def set_db(cls, db):
        """
        Set the active database thread instance.
        """
        cls.db = db

    @classmethod
    def inner(cls, fn):
        """
        Execute function synchronously on current thread, injecting the database instance.
        """
        @staticmethod
        def x(*args, **kwargs):
            return fn(cls.db, *args, **kwargs)

        return x

    @classmethod
    def queue(cls, fn):
        """
        Enqueue function for synchronous execution on the database thread and wait for result.
        """
        @staticmethod
        def x(*args, **kwargs):
            return cls.db.queue(fn, *args, **kwargs)

        return x

    @classmethod
    def async_(cls, fn):
        """
        Enqueue function for asynchronous fire-and-forget execution on the database thread.
        """
        @staticmethod
        def x(*args, **kwargs):
            return cls.db.async_(fn, *args, **kwargs)

        return x
