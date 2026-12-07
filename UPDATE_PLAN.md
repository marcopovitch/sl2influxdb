# Modernization Plan for `sl2influxdb`

This document describes the planned upgrade of the `sl2influxdb` project on the
branch `update/modernization`.

The codebase is old (Python 3, `setup.py`-based packaging, InfluxDB 1.x line protocol
via the legacy `influxdb` Python client, `docker-compose v3.4`, Grafana 8.x, Debian 9 base
image). The goal is to modernize the stack without breaking the existing behaviour.

---

## 1. Project snapshot

Current stack:

| Layer            | Current state                              |
|------------------|--------------------------------------------|
| Python           | Legacy `setup.py`, no `pyproject.toml`    |
| InfluxDB client  | `influxdb==5.3.1` (deprecated)            |
| ObsPy            | `obspy==1.2.2` (old, 2021-era)            |
| Docker base      | `debian:9-slim` (EOL)                     |
| docker-compose   | `version: '3.4'` (obsolete key)           |
| InfluxDB server  | `influxdb:1.8.10`                         |
| Grafana          | `grafana/grafana:8.4.3`                   |
| Dashboards       | JSON dashboards for Grafana 8.x           |

Main runtime flow:

1. `seedlink2influxdb` CLI parses options.
2. Optional FDSN station inventory is fetched to compute geohashes.
3. A SeedLink producer thread receives data.
4. A trace exporter and a latency/delay exporter push points to InfluxDB.

---

## 2. Objectives

1. Modern packaging with `pyproject.toml` and optional editable install.
2. Replace deprecated `influxdb` client with `influxdb-client`.
3. Upgrade ObsPy and remove deprecated API usage.
4. Refresh Docker images: Python 3.11+, modern Grafana, current InfluxDB 1.8.
5. Modernize `docker-compose.yml` (no `version` key, healthchecks where useful).
6. Keep existing dashboards working or migrate them to Grafana 10.x/11.x.
7. Add minimal CI (lint + unit tests) and code-quality tooling.

## 3. Planned changes by area

### 3.1 Packaging and dependencies

- [ ] Add `pyproject.toml` with project metadata, dependencies, and console script.
- [ ] Update `requirements.txt` to modern versions:
  - `influxdb-client` (works against InfluxDB 1.8 line protocol).
  - `obspy>=1.4` (latest stable).
  - `python-geohash` still used; verify compatibility.
- [ ] Pin minimum Python version (e.g. `>=3.9`) in metadata.

### 3.2 InfluxDB exporter

- [ ] Replace `influxdb.InfluxDBClient` with `influxdb_client.InfluxDBClient`.
- [ ] Switch from line-protocol string building to the client's point/WriteApi API.
- [ ] Preserve retention-policy and database management logic (`--dropdb`, `--keep`).
- [ ] Keep batch/flush behaviour (`flushtime`, `nb_data_max`).
- [ ] Add optional auth/token support for InfluxDB 2.x/3.x compatibility (future-proof).

### 3.3 SeedLink client

- [ ] Upgrade ObsPy and verify `EasySeedLinkClient` callbacks still work.
- [ ] Replace `datetime.utcnow()` (deprecated in Python 3.12) with `datetime.now(timezone.utc)`.
- [ ] Review `statefile` handling and `on_data` logic for any API changes.
- [ ] Remove `sys.exit()` calls inside threads; use the shutdown event cleanly.

### 3.4 Trace and delay exporters

- [ ] Update line-protocol generation to the new InfluxDB client API.
- [ ] Fix bare `except:` clauses and narrow exception handling.
- [ ] Replace `threading.Event.isSet()` (deprecated) with `is_set()`.
- [ ] Review queue-size reporting and timestamp construction.

### 3.5 Docker and orchestration

- [ ] Update `Dockerfile`:
  - Base image `python:3.11-slim` or `debian:12-slim` with Python 3.11.
  - Install `requirements.txt` via `pip` (or `uv` if introduced).
  - Multi-stage build to reduce final image size.
- [ ] Update `docker-compose.yml`:
  - Remove obsolete `version` key.
  - Use `influxdb:1.8` (latest patch) or plan migration to InfluxDB 2.x/3.x.
  - Upgrade Grafana to a current LTS (10.4.x or 11.x).
  - Replace deprecated `links` with `depends_on` and network aliases.
  - Add `healthcheck` for InfluxDB and Grafana where useful.

### 3.6 Grafana dashboards and provisioning

- [ ] Test existing JSON dashboards on the upgraded Grafana version.
- [ ] Migrate deprecated panel plugins:
  - `grafana-worldmap-panel` may need replacement (e.g. Geomap panel is now built-in).
  - `neocat-cal-heatmap-panel` may need version bump or replacement.
- [ ] Update provisioning YAML to current schema.
- [ ] Verify datasource URLs match the new `docker-compose` service names.

### 3.7 Code quality and tests

- [ ] Add `pytest` configuration and a minimal test suite:
  - Unit tests for line-protocol / point generation.
  - Mocked tests for SeedLink callbacks.
- [ ] Add `ruff` (or `flake8` + `black`) configuration.
- [ ] Update `.pre-commit-config.yaml` with modern hook versions.
- [ ] Add a GitHub Actions workflow for lint and tests.

### 3.8 Documentation

- [ ] Update `README.md`:
  - New install instructions.
  - Updated CLI help text.
  - Docker usage with the new compose file.
- [ ] Document any breaking changes (e.g. environment variables, dashboards).

---

## 4. Suggested implementation order

1. **Branch and packaging** — create `pyproject.toml`, update deps, make tests runnable.
2. **InfluxDB client migration** — the most invasive change; do it early with tests.
3. **ObsPy and thread cleanup** — adapt callbacks, fix deprecated calls.
4. **Docker and compose refresh** — update images and orchestration.
5. **Grafana dashboards** — validate and migrate panels/plugins.
6. **CI and docs** — add tests, lint, and update README.

---

## 5. Risks and open questions

- **InfluxDB 1.x vs 2.x/3.x**: the code currently targets 1.x line protocol. Migrating to
  InfluxDB 2.x/3.x requires token/auth changes and possibly a data migration. Decide whether
  to stay on 1.8 (easier) or move to 2.x (future-proof).
- **Dashboards**: JSON dashboards may need manual rework in Grafana 10/11; automated
  migration is not guaranteed.
- **SeedLink protocol**: ObsPy upgrades occasionally change SeedLink client behaviour;
  integration testing with a real or mocked server is needed.

---

## 6. Next steps

On this branch (`update/modernization`), the first concrete step is:

1. Create `pyproject.toml` with updated dependencies.
2. Replace the InfluxDB exporter to use `influxdb-client`.
3. Update the Dockerfile and `docker-compose.yml`.
4. Test and iterate.