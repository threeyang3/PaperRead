#!/bin/sh
# One-time provisioning only. Existing PaperFlow MCP units are not modified.
set -eu
test "$(id -u)" = 0
getent passwd paperflow-publish >/dev/null
getent group paperflow-publish >/dev/null
test ! -e /opt/pf-cloud && test ! -e /var/lib/pf-cloud || exit 20
for name in pf-plan pf-bridge pf-discover; do
    if getent passwd "$name" >/dev/null || getent group "$name" >/dev/null; then exit 21; fi
done
for group in pf-index pf-turns; do
    if getent group "$group" >/dev/null; then exit 22; fi
done
test ! -e /etc/systemd/system/pf-snapshot.path
for unit in pf-plan pf-discovery pf-turns pf-journal-check; do
    test ! -e "/etc/systemd/system/$unit.service"
    test ! -e "/etc/systemd/system/$unit.timer"
done
groupadd --system pf-index
groupadd --system pf-turns
for name in pf-plan pf-bridge pf-discover; do
    useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$name"
done
usermod -a -G pf-index,pf-turns pf-bridge
install -d -m 0755 /opt/pf-cloud /opt/pf-cloud/bin
install -d -m 0750 -o root -g paperflow-publish /opt/pf-cloud/publish
install -d -m 0711 -o root -g root /var/lib/pf-cloud
cd /var/lib/pf-cloud
install -d -m 2750 -o pf-plan -g pf-index public
install -d -m 2750 -o pf-discover -g pf-index discovery
install -d -m 0700 -o pf-bridge -g pf-bridge clients
install -d -m 0750 -o root -g pf-turns turns
install -d -m 2750 -o pf-bridge -g pf-turns turns/outbox
install -d -m 2750 -o paperflow-publish -g pf-turns turns/receipts
install -d -m 0700 -o paperflow-publish -g paperflow-publish turns/publisher
