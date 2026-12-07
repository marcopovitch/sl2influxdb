#!/usr/bin/env python3
"""InfluxDB exporter built on the influxdb-client (v2 API) library.

Works against InfluxDB 1.8 with its built-in v2-compatibility API
(``/api/v2`` endpoints, DBRP mapping database -> bucket) and against
InfluxDB 2.x/3.x natively.
"""

import logging

import requests.exceptions
from influxdb_client import InfluxDBClient
from influxdb_client.client.exceptions import InfluxDBError
from influxdb_client.client.write_api import SYNCHRONOUS
from influxdb_client.domain.dbrp_create import DBRPCreate
from influxdb_client.service.dbr_ps_service import DBRPsService

# default logger
logger = logging.getLogger('InfluxDBClient')

# organization used for the v2-compat API of InfluxDB 1.8
ORG = 'sl2influxdb'
# retention policy name mapped to the database (InfluxDB 1.x concept)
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
        self.client = None
        self.write_api = None

        # holds 'point' to be send to influxdb (1 by line)
        self.data = []

        # max batch size to send:  no more than 5000 (cf. influxdb doc.)
        self.nb_data_max = 5000

        # nb of request errors before aborting
        self.NB_MAX_TRY_REQUEST = 10

        url = 'http://%s:%s' % (host, port)
        self.client = InfluxDBClient(url=url, token='', org=ORG)
        self.write_api = self.client.write_api(write_options=SYNCHRONOUS)

        if db_management:
            self.prepare_db(db_management)

    def prepare_db(self, db_management):
        if db_management['drop_db']:
            self.drop_db()
        self.create_db()
        self.set_retention_policies(db_management['retention'])

    def _org_id(self):
        """Return the organization id for ORG (creating it if needed)."""
        orgs = self.client.organizations_api().find_organizations(org=ORG)
        for org in orgs or []:
            if org.name == ORG:
                return org.id
        org = self.client.organizations_api().create_organization(name=ORG)
        return org.id

    def _bucket_id(self, org_id):
        """Return the bucket id for the database (creating it if needed)."""
        buckets = self.client.buckets_api().find_buckets().buckets or []
        for bucket in buckets:
            if bucket.name == self.dbname:
                return bucket.id
        bucket = self.client.buckets_api().create_bucket(
            bucket_name=self.dbname, org=org_id)
        return bucket.id

    def drop_db(self, dbname=None):
        if not dbname:
            dbname = self.dbname
        logger.info("Drop %s database." % dbname)
        try:
            self._org_id()
            bucket = self.client.buckets_api().find_buckets(
                name=dbname).buckets
            for b in bucket or []:
                self.client.buckets_api().delete_bucket(bucket=b)
        except Exception as e:
            logger.warning(e)
            logger.warning("Can't drop %s database (not existing yet ?)."
                           % dbname)

    def create_db(self, dbname=None):
        if not dbname:
            dbname = self.dbname
        logger.info("Open/Create %s database." % dbname)
        try:
            org_id = self._org_id()
            self._bucket_id(org_id)
            # ensure a DBRP mapping exists so that the 1.x API (and the
            # dashboards using the 1.x data source) can read the data
            self._ensure_dbrp(org_id)
        except Exception as e:
            raise Exception("Can't create database %s (%s)!" % (dbname, e)) from e

    def _ensure_dbrp(self, org_id):
        """Map the database to its bucket (InfluxDB 1.x compatibility)."""
        dbrps = DBRPsService(self.client.api_client).get_dbr_ps(org=org_id)
        for dbrp in dbrps.content or []:
            if dbrp.database == self.dbname:
                return
        bucket_id = self._bucket_id(org_id)
        DBRPsService(self.client.api_client).post_dbrp(
            DBRPCreate(org=org_id, bucket_id=bucket_id,
                       database=self.dbname,
                       retention_policy=RP_NAME, default=True))

    def set_retention_policies(self, days, dbname=None):
        if not dbname:
            dbname = self.dbname
        name = RP_NAME
        logger.info("Setting %s retention policy on %s database, keep=%d days."
                    % (name, dbname, days))
        try:
            self._org_id()
            buckets = self.client.buckets_api().find_buckets(
                name=dbname).buckets or []
            for bucket in buckets:
                bucket.retention_rules = _retention_rules(days)
                self.client.buckets_api().update_bucket(bucket=bucket)
        except Exception:
            logger.info("Policy already exists. Changing to new policy !")

    def send_points(self, debug=False):
        """Send all data points to influxdb as line protocol."""
        data = '\n'.join(self.data[:self.nb_data_max])
        del self.data[:self.nb_data_max]

        nb_try = 0
        while True:
            nb_try += 1
            try:
                self.write_api.write(bucket=self.dbname, org=ORG,
                                     record=data)
            except (InfluxDBError, requests.exceptions.ConnectionError) as e:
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


def _retention_rules(days):
    """Build bucket retention rules (InfluxDB 2.x/1.8 v2-compat)."""
    from influxdb_client.domain.bucket_retention_rules import BucketRetentionRules
    return [BucketRetentionRules(
        type='expire', every_seconds=days * 86400)]
