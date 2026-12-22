"""In-memory registry of running chat generations, one per chat.

`lock` guards the registry. History writers hold it across "is a job running?"
and their transaction, so a job can't start in between.
"""
import threading

lock = threading.RLock()
_jobs = {}


class Job:
    def __init__(self, chat_id, regenerate, index):
        self.chat_id = chat_id
        self.regenerate = regenerate
        self.index = index              # position of the reply in the history
        self.text = ''
        self.error = None
        self.token_count = 0
        self.cancel = threading.Event()  # set by Stop
        self.finished = False
        self.cond = threading.Condition()


def get(chat_id):
    with lock:
        return _jobs.get(chat_id)


def add(job):
    with lock:
        _jobs[job.chat_id] = job


def finish(job):
    """Unregister first, then wake readers: once they see `finished`, the chat
    accepts saves again."""
    with lock:
        if _jobs.get(job.chat_id) is job:
            del _jobs[job.chat_id]
    with job.cond:
        job.finished = True
        job.cond.notify_all()
