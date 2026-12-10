#!/usr/bin/env bash
# Start every PlantPulse program automatically at boot (T-36).
#
# Run it on the Pi from the repository, as the user that owns it, with the
# project's virtual environment active (it asks for sudo when needed):
#
#     bash scripts/install_services.sh            # install or update, then start
#     bash scripts/install_services.sh --remove   # stop and remove the services
#
# It installs the units in systemd/ as system services that run as this user,
# so they start at boot with nobody logged in. Safe to run again: run it after
# a "git pull" that changes systemd/. It also installs plantpulse-health.timer,
# which runs scripts/check_system.py every 10 min and logs to data/health.log.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
RUN_USER="${SUDO_USER:-$USER}"
UNITS=(plantpulse-acquisition plantpulse-store plantpulse-rules plantpulse-screen plantpulse-web)
HEALTH=(plantpulse-health.service plantpulse-health.timer)
DEST=/etc/systemd/system

if [ "$RUN_USER" = "root" ]; then
    echo "Run this as the user that owns the repository, not as root." >&2
    exit 1
fi

if [ "${1:-}" = "--remove" ]; then
    sudo systemctl disable --now plantpulse-health.timer plantpulse.target "${UNITS[@]/%/.service}" 2>/dev/null || true
    for unit in plantpulse.target "${UNITS[@]/%/.service}" "${HEALTH[@]}"; do
        sudo rm -f "$DEST/$unit"
    done
    sudo systemctl daemon-reload
    echo "PlantPulse services removed. Mosquitto and Grafana were not touched."
    exit 0
fi

echo "== 1/5 Python"
# The services use the same Python as you: the active virtual environment,
# or the repository's .venv or venv folder.
if [ -n "${VIRTUAL_ENV:-}" ]; then
    PYTHON="$VIRTUAL_ENV/bin/python"
elif [ -x "$REPO/.venv/bin/python" ]; then
    PYTHON="$REPO/.venv/bin/python"
elif [ -x "$REPO/venv/bin/python" ]; then
    PYTHON="$REPO/venv/bin/python"
else
    echo "No virtual environment found. Activate the one with the Grove libraries and" >&2
    echo "the requirements (pip install -r requirements.txt), then run this again." >&2
    exit 1
fi
echo "using $PYTHON"
missing=""
for module in paho.mqtt flask requests jwt grove.adc; do
    "$PYTHON" -c "import $module" 2>/dev/null || missing="$missing $module"
done
if [ -n "$missing" ]; then
    echo "This Python cannot import:$missing" >&2
    echo "Install them in the virtual environment first (pip install -r requirements.txt;" >&2
    echo "the Grove libraries as in Lab 4)." >&2
    exit 1
fi

echo "== 2/5 Programs already running by hand"
# A second acquisition loop would fight over the sensors, and a second
# subscriber with the same MQTT client id would keep kicking the first one off.
# Processes started by the PlantPulse services themselves are fine: skip them.
running=""
for pid in $(pgrep -f 'plantpulse\.(acquisition|subscriber|rule_engine|led_service|status)|web_server\.py' || true); do
    grep -q 'plantpulse-[a-z]*\.service' "/proc/$pid/cgroup" 2>/dev/null && continue
    running="$running$(ps -o pid=,args= -p "$pid")"$'\n'
done
if [ -n "$running" ]; then
    echo "Stop these first (Ctrl+C in their terminals), then run this again:" >&2
    echo "$running" >&2
    exit 1
fi
echo "none"

echo "== 3/5 Mosquitto, Grafana and the database"
if ! dpkg -s mosquitto >/dev/null 2>&1; then
    echo "Mosquitto is not installed: see 'MQTT broker' in README.md, then run this again." >&2
    exit 1
fi
sudo systemctl enable --now mosquitto >/dev/null 2>&1
if dpkg -s grafana >/dev/null 2>&1; then
    sudo systemctl enable grafana-server >/dev/null 2>&1
    echo "Mosquitto and Grafana start at boot"
else
    echo "Mosquitto starts at boot (Grafana not installed: scripts/setup_grafana.sh)"
fi
(cd "$REPO" && "$PYTHON" -m plantpulse.storage)

echo "== 4/5 Install the services"
for unit in plantpulse.target "${UNITS[@]/%/.service}" "${HEALTH[@]}"; do
    sed -e "s|__USER__|$RUN_USER|g" -e "s|__REPO__|$REPO|g" -e "s|__PYTHON__|$PYTHON|g" \
        "$REPO/systemd/$unit" | sudo tee "$DEST/$unit" >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable plantpulse.target "${UNITS[@]/%/.service}" >/dev/null 2>&1
sudo systemctl enable --now plantpulse-health.timer >/dev/null 2>&1

echo "== 5/5 Start them"
sudo systemctl restart plantpulse.target
sleep 5
failed=0
for unit in "${UNITS[@]}"; do
    status="$(systemctl is-active "$unit" || true)"
    printf '  %-24s %s\n' "$unit" "$status"
    [ "$status" = "active" ] || failed=1
done
printf '  %-24s %s\n' "plantpulse-health.timer" "$(systemctl is-active plantpulse-health.timer || true)"
echo
if [ "$failed" = 0 ]; then
    echo "All programs are running and will start at every boot."
    echo "Check the whole chain with: $PYTHON scripts/check_system.py"
    echo "It also runs by itself every 10 min: tail data/health.log"
else
    echo "Something is not running. See why with: journalctl -u <name> -n 30 --no-pager"
    exit 1
fi
