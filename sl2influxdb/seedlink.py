#!/usr/bin/env python3

import logging
import os
import queue
import re
import threading
import time
from datetime import datetime, timezone
from io import StringIO

from lxml import etree
from obspy import UTCDateTime
from obspy.clients.seedlink import EasySeedLinkClient
from obspy.clients.seedlink.seedlinkexception import SeedLinkException

from sl2influxdb.threads import q, shutdown_event

# default logger
logger = logging.getLogger('obspy.seedlink')

# Timeout for the TCP connect and the is_connected() check inside connect().
# It must not stay in conn.timeout: obspy uses that same attribute as the
# collect() deadline, so a 10 s value makes collect() return SLTERMINATE on
# the first 10 s without a packet. obspy then waits netdly (30 s) before
# reconnecting, which the next collect() abort cuts short: the stream never
# comes back. _connect_with_timeout() confines the value to connect().
SL_CONNECT_TIMEOUT = 10
# Wait before re-entering the collect loop after it returned SLTERMINATE.
# obspy paces its own reconnects with netdly (30 s default).
SL_RESUBSCRIBE_DELAY = 5
# A server that closes the link straight away must not be hammered: the wait
# doubles up to this cap and resets once a link stayed up long enough.
SL_RESUBSCRIBE_DELAY_MAX = 120
SL_RESUBSCRIBE_STABLE = 300


def _connect_with_timeout(conn, timeout):
    """Make ``conn.connect`` the only place where ``conn.timeout`` is set.

    obspy >= 1.4 creates the connection with ``timeout=None``, which crashes
    in ``is_connected()`` during connect(), and the connection reconnects from
    inside ``collect()``, so the connect path itself has to carry the timeout.
    Setting it once for good would also bound ``collect()`` to that many
    seconds without a packet; restoring None afterwards leaves streaming
    uninterrupted while keeping a bounded TCP connect.
    """
    real_connect = conn.connect

    def connect():
        conn.timeout = timeout
        try:
            real_connect()
        finally:
            conn.timeout = None

    return connect


class MySeedlinkClient(EasySeedLinkClient):
    def __init__(self, server, streams, statefile, recover):
        EasySeedLinkClient.__init__(self, server, autoconnect=False)
        # Give connect() a bounded timeout without turning it into the
        # collect() deadline, then connect explicitly.
        self.conn.connect = _connect_with_timeout(self.conn,
                                                  SL_CONNECT_TIMEOUT)
        self.connect()
        self.selected_streams = []
        # get from server available streams
        self.stream_xml = self.get_info('STREAMS')
        # streams wanted by user
        for patterns in streams:
            if self.select_stream_re(patterns) is False:
                logger.critical("Error parsing %s. Ignoring ..." % patterns)

        self.statefile = statefile
        self.recover = recover

        # write in "trace queue"  timeout
        self.queue_timeout = 15  # sec

        # Ignore trace older than SL_TIME_MAX sec.
        self.SL_PACKET_TIME_MAX = 60. * 30.

        # resample signal if not None
        self.resample_rate = 10.  # Hz

        # self.conn.DFT_READBUF_SIZE = 10240

        # Time in seconds after which a `collect()` call will be interrupted.
        # self.conn.timeout = 10

        # Network timeout (seconds) (default is 120 sec)
        # self.conn.netto = 90

        # Network reconnect delay (seconds)  (default is 30 sec)
        # self.conn.netdly = 30

        self.show_too_old_packet_msg = {}

        if self.recover:
            if not os.path.exists(statefile) or os.path.getsize(statefile) == 0:
                logger.info("No state file %s, starting fresh." % statefile)
            else:
                self.conn.statefile = statefile
                # recover last packet indexes from previous run
                try:
                    self.conn.recover_state(statefile)
                except SeedLinkException as e:
                    logger.error(e)
                # prevent statefile to be overwitten each time a new packet
                # arrives (take too much ressources)
                self.conn.statefile = None

        self._stopped = False

        # The producer thread spends its life blocked in socket.recv() inside
        # collect(), so shutdown_event alone is never observed: closing the
        # link from here is what lets collect() return and the thread exit.
        threading.Thread(target=self._watch_shutdown, daemon=True,
                         name='seedlink-shutdown').start()

    def _watch_shutdown(self):
        shutdown_event.wait()
        logger.info("%s thread has catched *shutdown_event*" %
                    self.__class__.__name__)
        self._save_state()
        self.stop_seedlink()

    def _save_state(self):
        """Persist packet indexes.

        obspy >= 1.5 opens ``conn.statefile`` instead of its argument, so the
        attribute has to be set for the duration of the call.
        """
        if not self.recover:
            return
        if not any(stream.btime is not None
                   for stream in (self.conn.streams or [])):
            # Nothing received yet: an empty state file only makes the next
            # run fail its recovery instead of starting fresh.
            return
        self.conn.statefile = self.statefile
        try:
            self.conn.save_state(self.statefile)
        except (SeedLinkException, OSError) as e:
            logger.error("Cannot save state file: %s" % e)
        finally:
            self.conn.statefile = None

    def run(self):
        """Stream until shutdown; a terminated link never ends ingestion.

        ``EasySeedLinkClient.run()`` returns on the first SLTERMINATE, which
        would leave the producer thread dead, the container up and no data
        flowing at all. Re-entering the collect loop makes obspy reconnect and
        re-send the stream chain it already holds.
        """
        delay = SL_RESUBSCRIBE_DELAY
        while not shutdown_event.is_set():
            started = time.monotonic()
            try:
                EasySeedLinkClient.run(self)
            except SeedLinkException as e:
                logger.error("SeedLink error: %s" % e)
            except Exception:
                logger.exception("unexpected error in SeedLink collect loop")
            if shutdown_event.is_set():
                break
            if time.monotonic() - started >= SL_RESUBSCRIBE_STABLE:
                delay = SL_RESUBSCRIBE_DELAY
            else:
                delay = min(SL_RESUBSCRIBE_DELAY_MAX, delay * 2)
            logger.warning("SeedLink collect loop ended, resubscribing in %d s"
                           % delay)
            shutdown_event.wait(delay)
        logger.info("%s seedlink producer stopped"
                    % self.__class__.__name__)

    def get_stream_info(self):
        """Parse xml stream info returned by server."""
        stream_info = []
        self.stream_xml = self.stream_xml.replace('encoding="utf-8"', '')
        parser = etree.XMLParser(remove_blank_text=True)
        tree = etree.parse(StringIO(self.stream_xml), parser)
        root = tree.getroot()
        for s in root.iterchildren():
            if s.tag == "station":
                s_dic = dict(zip(s.keys(), s.values()))
                s_dic['channel'] = []
                stream_info.append(s_dic)
                for c in s.iterchildren():
                    if c.tag == "stream":
                        c_dic = dict(zip(c.keys(), c.values()))
                        s_dic['channel'].append(c_dic)
        return stream_info

    def show_stream_info(self):
        """Show xml parsed stream info returned by server."""
        info = self.get_stream_info()
        for s in info:
            for c in s['channel']:
                print(s['network'], s['name'])
                print(c['location'], c['seedname'], s['stream_check'])

    def select_stream_re(self, pattern):
        """Select stream based on regular expression."""
        try:
            net_re = re.compile(pattern[0])
            sta_re = re.compile(pattern[1])
            chan_re = re.compile(pattern[2])
            loc_re = re.compile(pattern[3])
        except Exception:
            return False

        info = self.get_stream_info()  # available streams from server
        for s in info:
            if not net_re.match(s['network']) or not sta_re.match(s['name']):
                continue
            for c in s['channel']:
                if chan_re.match(c['seedname']) \
                   and loc_re.match(c['location']):
                    self.add_stream(s['network'], s['name'],
                                    c['seedname'], c['location'])
        return True

    def add_stream(self, net, sta, chan, loc):
        """Add stream to be proceseed

        It is not possible to add location code here
        """
        self.select_stream(net, sta, chan)
        stream = ".".join([net, sta, loc, chan])
        self.selected_streams.append(stream)
        logger.info("stream %s added" % stream)

    def on_data(self, trace):
        """Implement the on_data callback."""
        channel = trace.get_id()
        if channel not in self.selected_streams:
            return

        now = datetime.now(timezone.utc)
        endtime = trace.stats['endtime']
        sample_rate = trace.stats['sampling_rate']

        # filter out too old data
        latency = UTCDateTime(now) - endtime
        if self.SL_PACKET_TIME_MAX and latency > self.SL_PACKET_TIME_MAX:
            if logger.getEffectiveLevel() <= logging.INFO:
                # Show when a channel becomes unavailable
                # ie. latency > threshold
                if channel not in self.show_too_old_packet_msg or \
                   self.show_too_old_packet_msg[channel] is True:
                    msg = "[%s] latency too high (%.1f s), " % \
                           (channel, latency) + \
                           "trace disabled until latency < %.1f s" % \
                           (self.SL_PACKET_TIME_MAX)
                    logger.info(msg)
                    self.show_too_old_packet_msg[channel] = False

            if shutdown_event.is_set():
                logger.info("%s thread has catched *shutdown_event*" %
                            self.__class__.__name__)
                self.stop_seedlink()
            return

        if logger.getEffectiveLevel() <= logging.INFO:
            # Show when a channel becomes available ie. latency < threshold
            if channel not in self.show_too_old_packet_msg or \
               self.show_too_old_packet_msg[channel] is False:
                self.show_too_old_packet_msg[channel] = True
                msg = "[%s] latency is %.1f  < %.1f s, " % \
                      (channel, latency, self.SL_PACKET_TIME_MAX) + \
                      "trace enabled"
                logger.info(msg)

        # resample data
        if self.resample_rate:
            try:
                trace.resample(self.resample_rate)
            except Exception:
                msg = "Can't resample %s(%.2f Hz) to %.2f Hz" % \
                    (channel, sample_rate, self.resample_rate)
                logger.warning(msg)

        try:
            q.put(trace, block=True, timeout=self.queue_timeout)
        except queue.Full:
            logger.error("Queue is full and timeout(%ds) reached !" %
                         self.queue_timeout)
            logger.error("Ignoring data !")

    def on_terminate(self):
        """Collect loop returned SLTERMINATE (server END or close()).

        Not fatal: run() re-subscribes. The sequence numbers live in the
        connection's stream chain, which survives the disconnect, so they are
        still worth persisting here.
        """
        logger.warning("[%s] SeedLink collect loop terminated" %
                       datetime.now(timezone.utc))
        self._save_state()

    def on_seedlink_error(self):
        logger.error("[%s] seedlink error." % datetime.now(timezone.utc))

    def stop_seedlink(self):
        """Persist packet indexes and end the collect loop. Idempotent."""
        if self._stopped:
            return
        self._stopped = True
        # ask collect() to stop at the next complete packet and keep it from
        # reconnecting while we shut down
        self.conn.terminate()
        self.conn.set_net_delay(0)
        self.conn.set_net_timeout(0)
        # packet indexes are still intact here; obspy's own close() would
        # disconnect() first and then write the emptied state over them
        self._save_state()
        # unblock the recv() that keeps collect() busy
        self.conn.close()
