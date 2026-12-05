#!/bin/bash
set -euo pipefail
umask 077
revision=${1:?Pass an operations commit}
lane=${2:?Pass qa or practice}
case "$lane" in qa|practice) ;; *) exit 2 ;; esac
base=/opt/nvda/market-demo
test -f "$base/keys.env"
test -f "$base/token-hashes.json"
cd /opt/nvda/repo
git fetch origin main
for file in market_fixture.py replay_setup.py replay_setup.html; do
    git show "$revision:deploy/$file" > "$base/$file"
done
cp /opt/nvda/deployed-sha "$base/deployed-sha"
for target in qa practice; do
    install -d -m 700 "$base/$target"
    git show "$revision:deploy/demo.compose.yaml" > "$base/$target/compose.yaml"
    if [ ! -f "$base/$target/.env" ]; then
        printf 'COMPOSE_PROJECT_NAME=nvda-market-%s\nDATA_MODE=offline\nIMAGE_TAG=sha-%s\n' \
            "$target" "$(cat "$base/deployed-sha")" > "$base/$target/.env"
    fi
done
for other in qa practice; do
    if [ "$other" != "$lane" ]; then (cd "$base/$other" && docker compose down); fi
done
(cd "$base/$lane" && docker compose up -d --no-build --wait --wait-timeout 90)

cat > /etc/systemd/system/nvda-market-fixture.service <<'UNIT'
[Unit]
Description=NVDA practice Market API
After=network-online.target
[Service]
ExecStart=/usr/bin/python3 /opt/nvda/market-demo/market_fixture.py
Environment=DEMO_DATASET=/opt/nvda/repo/data/nvda.csv
Environment=DEMO_TOKEN_HASHES=/opt/nvda/market-demo/token-hashes.json
Environment=DEMO_STATE=/opt/nvda/market-demo/sessions.json
Restart=on-failure
UMask=0077
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/opt/nvda/market-demo
[Install]
WantedBy=multi-user.target
UNIT
cat > /etc/systemd/system/nvda-market-practice.service <<UNIT
[Unit]
Description=NVDA practice setup window
After=docker.service nvda-market-fixture.service
Requires=docker.service nvda-market-fixture.service
[Service]
ExecStart=/usr/bin/python3 $base/replay_setup.py
Environment=REPLAY_SETUP_ROOT=$base/$lane
Environment=REPLAY_SETUP_PORT=18086
Environment=REPLAY_SETUP_DEMO_URL=https://13-239-232-157.sslip.io/demo-market
EnvironmentFile=$base/keys.env
Restart=on-failure
UMask=0077
PrivateTmp=true
ProtectSystem=full
ProtectHome=true
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable nvda-market-fixture.service nvda-market-practice.service
systemctl restart nvda-market-fixture.service nvda-market-practice.service
systemctl is-active nvda-market-fixture.service nvda-market-practice.service

# The public grader still uses its own root and key; only the portal files change here.
live=/opt/nvda/replay-setup
for file in replay_setup.py replay_setup.html; do
    if ! cmp -s "$base/$file" "$live/$file"; then
        cp "$base/$file" "$live/$file"
    fi
done
systemctl restart nvda-replay-setup.service
git show "$revision:deploy/replay.Caddyfile" > "$base/replay.Caddyfile"
if ! cmp -s "$base/replay.Caddyfile" "$live/replay.Caddyfile"; then
    cat "$base/replay.Caddyfile" > "$live/replay.Caddyfile"
    docker exec nvda-replay-https caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
    docker restart nvda-replay-https
fi
