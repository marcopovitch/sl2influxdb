#!/usr/bin/env python3

import logging
from calendar import timegm
from datetime import datetime, timezone

from obspy import UTCDateTime

from sl2influxdb.influx import InfluxDBExporter
from sl2influxdb.threads import last_packet_time, lock, shutdown_event

# default logger
logger = logging.getLogger("DelayInfluxDBExporter")


class LatencyDelayInfluxDBExporter(InfluxDBExporter):
    def __init__(
        self, host, port, dbname, user, pwd, flushtime, db_management=False, geohash=None
    ):
        super().__init__(
            host, port, dbname, user, pwd, flushtime, db_management, geohash
        )
        self.refresh_rate = 1.0  # sec.

    def make_channel_latency_delay(self, channel, last_packet):
        """Latency and Delay computation

        Latency is the elapsed time between the current time and
        the time of the last sample from the last received packet.

        Delay is the elapsed time between two consecutive packet.
        Delay value is computed at each self.refresh_rate seconds,
        if no new packet was received, delay time increase linearly.

        Warning : definition may differ from other implementation
        (http://www.seiscomp3.org/doc/jakarta/current/apps/scqc.html)
        """
        now = datetime.now(timezone.utc)
        delay = UTCDateTime(now) - last_packet["timestamp"]
        latency = UTCDateTime(now) - last_packet["endtime"]

        try:
            geohash_tag = ",geohash=%s" % self.geohash[channel]
        except KeyError:
            geohash_tag = ""

        t = timegm(now.utctimetuple()) * 1e9 + now.microsecond * 1e3
        t_str = str(int(t))

        # delay
        s = (
            "delay,channel=%s" % channel
            + geohash_tag
            + " value=%.2f " % delay
            + "%s" % t_str
        )
        self.data.append(s)

        # latency
        latency_line = (
            "latency,channel="
            + channel
            + geohash_tag
            + " value="
            + "%.1f " % latency
            + str(int(t))
        )
        self.data.append(latency_line)

    def manage_data(self):
        """Prepare data to be sent to influxdb."""
        lock.acquire()
        for c in last_packet_time.keys():
            self.make_channel_latency_delay(c, last_packet_time[c])
        lock.release()

        try:
            self.send_points()
        except Exception as e:
            logger.critical(e)
            shutdown_event.set()
        return True

    def run(self):
        """Main loop."""
        while True:
            self.manage_data()
            shutdown_event.wait(self.refresh_rate)
            if shutdown_event.is_set():
                logger.info(
                    "%s thread has catched *shutdown_event*" % self.__class__.__name__
                )
                return
