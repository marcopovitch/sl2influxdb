#!/usr/bin/env python3

import logging
import threading
from queue import Queue

from obspy import UTCDateTime
from obspy.clients.seedlink.seedlinkexception import SeedLinkException

# default logger
logger = logging.getLogger('threads')

# variable shared by threads
BUF_SIZE = 1000000
q = Queue(BUF_SIZE)
shutdown_event = threading.Event()
last_packet_time = {}
lock = threading.Lock()


# Age given to the fake packet seeded for a channel that has not been heard
# from yet. 3600 s matches the black step of the dashboards' thresholds, so an
# unreachable channel is in the worst latency class from the very start
# (the exporter adds a little while the threads come up).
SEED_PACKET_AGE = 3600


def seed_last_packet_time(channels):
    """Register every expected channel as if it had sent a packet long ago.

    *last_packet_time* is only filled when a trace arrives, so a selected
    channel that never comes online gets no entry: the latency-delay exporter
    writes nothing for it and the dashboard cannot show the outage. Dating
    the fake packet one hour back makes delay and latency start in the worst
    (black) threshold class and grow until the first real packet. Channels
    that already have an entry are left alone.
    """
    start = UTCDateTime() - SEED_PACKET_AGE
    with lock:
        for channel in channels:
            last_packet_time.setdefault(
                channel, {'timestamp': start, 'endtime': start})


class ProducerThread(threading.Thread):
    def __init__(self, group=None, target=None, name=None,
                 slclient=None, args=(), kwargs=None, verbose=None):
        super().__init__()
        self.name = name
        try:
            self.slclient = slclient(args[0], args[1], args[2], args[3])
        except SeedLinkException as e:
            self.force_shutdown(e)

    def run(self):
        try:
            self.slclient.run()
        except SeedLinkException as e:
            self.force_shutdown(e)

    def force_shutdown(self, msg):
        logger.error(msg)
        logger.error("%s thread has called force_shutdown()" %
                     self.name)
        shutdown_event.set()


class ConsumerThread(threading.Thread):
    def __init__(self, group=None, target=None, name=None,
                 dbclient=None, args=(), kwargs=None, verbose=None):
        super().__init__()
        self.name = name
        try:
            self.dbclient = dbclient(args[0], args[1], args[2],
                                     args[3], args[4], args[5],
                                     args[6], args[7])
        except Exception as e:
            self.force_shutdown(e)
            return

        self.dbclient.force_shutdown = self.force_shutdown

    def run(self):
        self.dbclient.run()

    def force_shutdown(self, msg):
        logger.error(msg)
        logger.error("%s thread has called force_shutdown()" %
                     self.name)
        shutdown_event.set()
