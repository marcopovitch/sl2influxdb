FROM python:3.12-slim AS build

ENV DEBIAN_FRONTEND=noninteractive

RUN set -ex \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        g++ \
        python3-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build

COPY pyproject.toml README.md ./
COPY sl2influxdb ./sl2influxdb

RUN pip install --no-cache-dir build \
    && python -m build --wheel --outdir dist \
    && pip install --no-cache-dir --upgrade dist/*.whl

FROM python:3.12-slim

LABEL maintainer="Marc Grunberg <marc.grunberg@unistra.fr>"

ENV SL2INFLUXDB_DIR /opt/sl2influxdb

COPY --from=build /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=build /usr/local/bin/seedlink2influxdb /usr/local/bin/seedlink2influxdb
COPY run.sh /run.sh

RUN set -ex \
    && chmod +x /run.sh \
    && useradd -ms /bin/bash sysop \
    && mkdir /data \
    && chown sysop:users /data

USER sysop

ENTRYPOINT ["/run.sh"]
