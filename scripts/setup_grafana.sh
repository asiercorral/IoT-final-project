#!/usr/bin/env bash
# Install Grafana on the Raspberry Pi and load the PlantPulse dashboard (T-31).
#
# Run it on the Pi from the repository, as the user that owns the repository
# (it asks for sudo when needed). Safe to run again: it skips what is done.
#
#     bash scripts/setup_grafana.sh
#
# Then open http://<pi-address>:3000/ (first login admin / admin).
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
DB="$REPO/data/plantpulse.db"
PLUGIN="frser-sqlite-datasource"

echo "== 1/5 Grafana"
if ! dpkg -s grafana >/dev/null 2>&1; then
    sudo apt-get install -y apt-transport-https wget gpg
    sudo mkdir -p /etc/apt/keyrings
    wget -q -O - https://apt.grafana.com/gpg.key | gpg --dearmor \
        | sudo tee /etc/apt/keyrings/grafana.gpg >/dev/null
    echo "deb [signed-by=/etc/apt/keyrings/grafana.gpg] https://apt.grafana.com stable main" \
        | sudo tee /etc/apt/sources.list.d/grafana.list >/dev/null
    sudo apt-get update
    sudo apt-get install -y grafana
else
    echo "already installed"
fi
sudo apt-get install -y acl >/dev/null   # setfacl, for step 4

echo "== 2/5 SQLite plugin ($PLUGIN)"
# grafana-cli is deprecated and fails on Grafana 13 ("Could not find config
# defaults"); "grafana cli" needs the paths of the Debian package spelled out.
gcli() {
    sudo grafana cli --homepath /usr/share/grafana --config /etc/grafana/grafana.ini \
        --pluginsDir /var/lib/grafana/plugins "$@"
}
if gcli plugins ls 2>/dev/null | grep -q "$PLUGIN"; then
    echo "already installed"
else
    gcli plugins install "$PLUGIN"
fi
# "sudo grafana cli" leaves root-owned files; Grafana must write there itself
# (it installs and updates its own plugins at start-up).
sudo chown -R grafana:grafana /var/lib/grafana/plugins

echo "== 3/5 Data source and dashboard provisioning"
for kind in datasources dashboards; do
    sed "s|__REPO__|$REPO|g" "$REPO/config/grafana/provisioning/$kind/plantpulse.yaml" \
        | sudo tee "/etc/grafana/provisioning/$kind/plantpulse.yaml" >/dev/null
done

echo "== 4/5 Read access for the grafana user"
# The database must exist, even empty, so Grafana can open it.
(cd "$REPO" && python3 -m plantpulse.storage --db "$DB")
# Home folders are private on Raspberry Pi OS: let only the grafana user pass
# through the folders above the repository and read the database and dashboards.
dir="$REPO"
while [ "$dir" != "/" ]; do
    sudo setfacl -m u:grafana:x "$dir"
    dir="$(dirname "$dir")"
done
sudo setfacl -m u:grafana:rx "$REPO/data" "$REPO/config" "$REPO/config/grafana" \
    "$REPO/config/grafana/dashboards"
sudo setfacl -m u:grafana:r "$DB" "$REPO/config/grafana/dashboards/"*.json
# New files in data/ (the SQLite journal) are readable by grafana too
sudo setfacl -d -m u:grafana:r "$REPO/data"
# Grafana's systemd unit sets ProtectHome=true, which hides /home from it
# whatever the permissions. Read-only access is all it needs.
sudo mkdir -p /etc/systemd/system/grafana-server.service.d
printf '[Service]\n# PlantPulse: the database and dashboard are in the home folder\nProtectHome=read-only\n' \
    | sudo tee /etc/systemd/system/grafana-server.service.d/plantpulse.conf >/dev/null
sudo systemctl daemon-reload

echo "== 5/5 Start Grafana"
sudo systemctl enable grafana-server >/dev/null 2>&1
sudo systemctl restart grafana-server

# The first start sets up Grafana's own database and takes a while on a Pi.
echo -n "waiting for Grafana to answer on port 3000"
for _ in $(seq 60); do
    if curl -sf http://localhost:3000/api/health >/dev/null; then
        address="$(hostname -I | awk '{print $1}')"
        echo
        echo
        echo "Grafana is ready: open http://${address}:3000/ (first login admin / admin),"
        echo "then Dashboards > PlantPulse > PlantPulse – plant readings."
        exit 0
    fi
    echo -n "."
    sleep 5
done
echo
echo "Grafana did not answer within 5 minutes. Its last errors:"
sudo journalctl -u grafana-server -n 80 --no-pager | grep -iE "error|fail" | tail -10
exit 1
