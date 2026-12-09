# Seedlink to InfluxDB

Dump SeedLink (seismological) time series into [InfluxDB](https://influxdata.com) and
plot them with [Grafana](http://grafana.org): waveforms, real-time latency and delay,
station maps (Grafana's built-in geomap panel), etc.

The exporter runs against InfluxDB 1.x (1.8 in the bundled compose file) and keeps
streaming across SeedLink disconnections: the collect loop re-subscribes and reuses the
stream chain it already holds.

A `Dockerfile` and a `docker-compose.yml` are available [here](#using-docker).

## Workflow

![Detailed swimlane workflow: orchestration, SeedLink collection, trace and latency/delay export, InfluxDB storage, Grafana, recovery and shutdown](img/workflow-detail.svg)

Detailed runtime workflow in the classic light theme: startup, streaming, export,
offline-channel seeding, recovery and shutdown. A compact macro overview is available
in [img/workflow-overview.svg](img/workflow-overview.svg). Generated from the source at
commit `cf79844`.

## Install

```bash
pip install .
```

Requires Python >= 3.9.

## Usage

```bash
~$ seedlink2influxdb --help
usage: seedlink2influxdb [-h] [--dbserver DBSERVER] [--dbport DBPORT]
                         [--slserver SLSERVER] [--slport SLPORT]
                         [--fdsnserver FDSNSERVER] [--streams STREAMS]
                         [--flushtime FLUSHTIME] [--db DB] [--dropdb]
                         [--keep KEEP] [--recover] [-v]

options:
  -h, --help            show this help message and exit
  --dbserver DBSERVER   InfluxDB server name
  --dbport DBPORT       InfluxDB server port
  --slserver SLSERVER   seedlink server name
  --slport SLPORT       seedlink server port
  --fdsnserver FDSNSERVER
                        fdsn station server name
  --streams STREAMS     streams to fetch (regexp): [('.*','.*','.*Z','.*')]
  --flushtime FLUSHTIME
                        when to force the data flush to influxdb
  --db DB               InfluxDB name to use
  --dropdb              [WARNING] drop previous database !
  --keep KEEP           how many days to keep data
  --recover             use seedlink statefile to save/get streams from last
                        run
  -v, --verbose         Can be supplied multiple time to increase verbosity
                        (default: ERROR).
```

`--streams` takes a Python literal: a list of `(network, station, channel, location)`
regular expressions, e.g. `[('FR','.*','(HHZ|EHZ|ELZ)','.*')]`.

Example:

```bash
seedlink2influxdb \
    --dbserver localhost \
    --dbport 8086 \
    --slserver rtserve.resif.fr \
    --fdsnserver http://ws.resif.fr \
    --db eost2 \
    --keep 1
```

> **Note**
>
> `--fdsnserver` is optional. It is queried once at startup and *can be slow* when the
> server exposes many stations. The coordinates are only used to compute a geohash per
> channel, needed to plot measurements on a map.

> **Note**
>
> Verbosity: default `ERROR`, `-v` `WARNING`, `-vv` `INFO`, `-vvv` `DEBUG`.

### Offline channels

Latency and delay are computed for every channel selected by `--streams`, even those
that never send a packet. At startup each selected channel is registered as if its last
packet was received one hour earlier: unreachable stations therefore appear immediately
in the worst (black) latency class and keep degrading until their first real packet
arrives.

### Shutdown

`SIGINT`/`SIGTERM` save the SeedLink state (with `--recover`) and close the connection
cleanly. Restarting with `--recover` resumes from the saved packet indexes.

## Screenshot

### Delay/Latency geomap

<img src="https://user-images.githubusercontent.com/4367036/157223621-29a7d92b-4c7d-40be-8fce-c8a2794e1b8a.png" width="350">

### Delay/Latency board

<img src="https://user-images.githubusercontent.com/4367036/157223937-fce074a2-2500-4f63-b5e7-7adb0342d12e.jpg" width="350">

### Waveform, RMS, latency plots for a given station

<img src="https://cloud.githubusercontent.com/assets/4367036/12712707/95e9f498-c8ca-11e5-8115-cabb66dbf692.png" width="350">

### Traces for multiple stations
<img src="https://user-images.githubusercontent.com/4367036/157225061-275e1f09-5ed6-48bb-95d8-7e7b1ce2f0db.png" width="350">

## InfluxDB

Exported measurements:

* **queue**: internal messages producer queue (SeedLink thread) and consumer queue
  (InfluxDB exporter thread)
  * tags
    * **type**=(consumer|producer)
  * field
    * **size**=queue size
  * timestamp
* **count**: amplitude in count (waveforms)
  * tags
    * **channel** = channel name (eg. FR.WLS.00.HHZ)
  * field
    * **value** = amplitude
  * timestamp
* **latency**: SeedLink packet propagation time from station to datacenter
  * tags
    * **channel** = channel name
    * **geohash** = station coordinates geohash
  * field
    * **value** = latency in seconds
  * timestamp
* **delay**: time since the last SeedLink packet was received
  * tags
    * **channel** = channel name (eg. FR.WLS.00.HHZ)
    * **geohash** = station coordinates geohash
  * field
    * **value** = delay in seconds
  * timestamp

The exporter creates the database and a `in_days` retention policy (`--keep` days),
optionally dropping the previous database first (`--dropdb`).

## Dependencies

* [obspy](https://github.com/obspy/obspy/wiki) (>= 1.4, < 2)
* [influxdb (1.x API client)](https://github.com/influxdata/influxdb-python)
* [python-geohash](https://pypi.org/project/python-geohash/)
* [lxml](https://lxml.de/)
* [Grafana](http://grafana.org) 11.x, whose built-in geomap panel replaces the old
  worldmap plugin

## Using docker

`docker-compose.yml` defines InfluxDB 1.8, Grafana 11.6.1 and three exporters:
`sl2generic` (remote SeedLink server), `sl2local` (local SeedLink/FDSN servers) and
`sl2raspberryshake` (RaspberryShake).

Exporters are grouped in Compose profiles so that only one runs at a time:

| Profile | Services |
| --- | --- |
| `generic` (default) | `sl2generic`, `grafana` |
| `local` | `sl2local`, `grafana` |
| `rshake` | `sl2raspberryshake`, `rshakegrafana` |

`influxdb` has no profile and always starts. The default profile is set in `.env`
(`COMPOSE_PROFILES=generic`); `--profile` overrides it.

```bash
docker compose --profile '*' build    # build the three exporters once
docker compose up -d                  # influxdb + sl2generic + grafana
docker compose --profile local up -d  # influxdb + sl2local + grafana
docker compose --profile rshake up -d # influxdb + sl2raspberryshake + rshakegrafana
```

`docker compose build` only builds the services of the active profile (`generic` by
default); use `docker compose --profile '*' build` to prepare all of them.

Profiles are exclusive when selected on the command line, but `up` does not stop
containers from another profile that is already running. When switching, stop the
previous exporter first, e.g. `docker compose stop sl2generic` before starting the
`local` profile.

Named volumes (`sl2influxdb_influxdb_data`, `sl2influxdb_grafana_data`, ...) are defined
in the compose file and created automatically; measurements persist across restarts.
`docker compose down -v` deletes them.

### Configuration

Each exporter service is configured through environment variables read by `run.sh`:

* **SEEDLINK_SERVER** (required): SeedLink server host.
* **SEEDLINK_PORT**: SeedLink server port (default `18000`).
* **FDSN_WS_STATION_SERVER**: FDSN station server (default `RESIF`); used for geohash.
* **SEEDLINK_STREAMS**: stream regexp list, without spaces.
* **DB_NAME**: InfluxDB database (default `eost`).
* **KEEP**: retention in days (default `2`).
* **FLUSHTIME**: force a flush to InfluxDB after that many seconds without data.
* **RECOVER**: set to any non-empty value to enable `--recover`.
* **DROPDB**: set to any non-empty value to enable `--dropdb`.
* **INFLUXDB_PORT_8086_TCP_ADDR** / **INFLUXDB_PORT_8086_TCP_PORT**: InfluxDB address.

### Services

#### RaspberryShake

Ready to run when your RaspberryShake is reachable at `rs.local`:

```bash
docker compose --profile rshake up -d
docker compose logs -f sl2raspberryshake
```

#### Generic SeedLink server

This is the default profile. Set the environment variables above for the `sl2generic`
service in `docker-compose.yml`, then:

```bash
docker compose up -d
docker compose logs -f sl2generic
```

#### Local SeedLink/FDSN servers

The `sl2local` service reads SeedLink and FDSN station servers exposed on the Docker
host (`host.docker.internal:10002` and `:10003` by default). Adjust the environment
variables in `docker-compose.yml` if they run elsewhere, then:

```bash
docker compose --profile local up -d
docker compose logs -f sl2local
```

### Access to the Grafana interface

* the EOST dashboards: [http://localhost:3000](http://localhost:3000)
* the RaspberryShake dashboards: [http://localhost:3001](http://localhost:3001)

Both use `admin` / `admin`. Dashboards are provisioned from `dashboard/`
(`rshake_provisioning/` for the RaspberryShake instance).

### Stop services

```bash
docker compose down               # active profile only
docker compose --profile '*' down # every profile
```

`down` only removes the containers of the active profile; stopped containers from other
profiles stay until `--profile '*' down`. Add `-v` to delete the data volumes as well.
