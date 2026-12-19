"""Two shared bytes per active job, visible before the next worker dispatch."""
from mmap import mmap
from time import sleep

PAUSED, CLEARED = range(2)
flags = mmap(-1, 2)


def attach(name):
    global flags
    flags = mmap(-1, 2, tagname=name)


def wait_running():
    while flags[PAUSED]:
        sleep(0.05)


def take():
    wait_running()
    return not flags[CLEARED]


def queued(items):
    iterator = iter(items)
    while take():
        item = next(iterator, None)
        if item is None:
            return
        yield item
