FROM python:3.12-slim

# net-snmp CLI tools (snmpget) -- shelling out to these is more battle-tested
# for Cisco/APC OID quirks (counter types, enums) than a pure-Python SNMP
# library, and lets you debug with the exact same snmpget/snmpwalk commands
# used to verify OIDs in the first place.
RUN apt-get update && apt-get install -y --no-install-recommends snmp iputils-ping \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY collector/ /app/collector/
COPY web/ /app/web/
COPY config.yaml /app/config.yaml

RUN mkdir -p /app/web/data

EXPOSE 8080
# Actual port is set via WEB_PORT in docker-compose.yml (host networking
# means EXPOSE/ports: mapping is a no-op -- this line is documentation only)

# Runs the collector loop and a plain http.server side by side in one
# container -- deliberately simple, no supervisor/process manager for
# something this small.
CMD ["bash", "-c", "python /app/collector/main.py & python -m http.server ${WEB_PORT:-8080} --directory /app/web & wait -n"]
