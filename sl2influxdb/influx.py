#!/usr/bin/env python3
"""InfluxDB exporter built on the influxdb (1.x API) library.

Works against InfluxDB 1.x and 1.8 (which exposes the 1.x HTTP API).
"""

import logging

import requests.exceptions
from influxdb import InfluxDBClient

# default logger
logger = logging.getLogger('InfluxDBClient')

# retention policy name (InfluxDB 1.x concept)
RP_NAME = 'in_days'


class InfluxDBExporter:
    def __init__(self, host, port,
                 dbname, user, pwd,
                 flushtime,
                 db_management, geohash=None):
        self.host = host
        self.port = port
        self.dbname = dbname
        self.user = user
        self.pwd = pwd
        self.flushtime = flushtime
        self.geohash = geohash if geohash is not None else {}

        # holds 'point' to be send to influxdb (1 by line)
        self.data = []

        # max batch size to send:  no more than 5000 (cf. influxdb doc.)
        self.nb_data_max = 5000

        # nb of request errors before aborting
        self.NB_MAX_TRY_REQUEST = 10

        self.client = InfluxDBClient(
            host=host, port=port, username=user, password=pwd)

        if db_management:
            self.prepare_db(db_management)

    def prepare_db(self, db_management):
        if db_management['drop_db']:
            self.drop_db()
        self.create_db()
        self.set_retention_policies(db_management['retention'])

    def drop_db(self, dbname=None):
        if not dbname:
            dbname = self.dbname
        logger.info("Drop %s database." % dbname)
        try:
            self.client.drop_database(dbname)
        except Exception as e:
            logger.warning(e)
            logger.warning("Can't drop %s database (not existing yet ?)."
                           % dbname)

    def create_db(self, dbname=None):
        if not dbname:
            dbname = self.dbname
        logger.info("Open/Create %s database." % dbname)
        try:
            self.client.create_database(dbname)
        except Exception as e:
            raise Exception("Can't create database %s (%s)!" % (dbname, e)) from e

    def set_retention_policies(self, days, dbname=None):
        if not dbname:
            dbname = self.dbname
        name = RP_NAME
        logger.info("Setting %s retention policy on %s database, keep=%d days."
                    % (name, dbname, days))
        try:
            self.client.create_retention_policy(
                name, '%dd' % days, 1, database=dbname, default=True)
        except Exception:
            logger.info("Policy already exists. Changing to new policy !")
            try:
                self.client.drop_retention_policy(dbname, name)
                self.client.create_retention_policy(
                    name, '%dd' % days, 1, database=dbname, default=True)
            except Exception as e:
                logger.warning("Can't change retention policy: %s" % e)

    def send_points(self, debug=False):
        """Send all data points to influxdb as line protocol."""
        data = '\n'.join(self.data[:self.nb_data_max])
        del self.data[:self.nb_data_max]

        nb_try = 0
        while True:
            nb_try += 1
            try:
                self.client.write_points(
                    data,
                    database=self.dbname,
                    protocol='line')
            except (requests.exceptions.ConnectionError,
                    requests.exceptions.HTTPError) as e:
                if nb_try > self.NB_MAX_TRY_REQUEST:
                    raise e
                else:
                    logger.error("Request failed (%s)" % e)
                    logger.error("retrying (%d/%d)" %
                                 (nb_try, self.NB_MAX_TRY_REQUEST))
                    continue
            break

    def run(self):
        pass
