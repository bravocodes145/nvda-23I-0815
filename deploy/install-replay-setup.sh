#!/bin/bash
# Install the operations window without checking out or restarting the grading app.
set -euo pipefail
revision=${1:?Provide the operations commit}
setup_dir=/opt/nvda/replay-setup
cd /opt/nvda/repo
test -f "$setup_dir/setup.env"
chmod 600 "$setup_dir/setup.env"
git fetch origin main
for name in replay_setup.py replay_setup.html replay.Caddyfile nvda-replay-setup.service; do
    git show "$revision:deploy/$name" > "$setup_dir/$name"
done
install -m 644 "$setup_dir/nvda-replay-setup.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable nvda-replay-setup.service
systemctl restart nvda-replay-setup.service

host=$(sed -n 's/^REPLAY_SETUP_ORIGIN=https:\/\///p' "$setup_dir/setup.env")
[[ $host =~ ^[a-zA-Z0-9.-]+$ ]]
image=caddy:2.11.9-alpine
docker pull "$image"
docker run --rm -e "REPLAY_SETUP_HOST=$host" \
    -v "$setup_dir/replay.Caddyfile:/etc/caddy/Caddyfile:ro" "$image" \
    caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
if docker container inspect nvda-replay-https >/dev/null 2>&1; then
    docker rm -f nvda-replay-https >/dev/null
fi
docker run -d --name nvda-replay-https --restart unless-stopped --network host \
    --read-only --cap-drop ALL --cap-add NET_BIND_SERVICE --security-opt no-new-privileges \
    --log-opt max-size=10m --log-opt max-file=3 --env "REPLAY_SETUP_HOST=$host" \
    -v "$setup_dir/replay.Caddyfile:/etc/caddy/Caddyfile:ro" \
    -v nvda-replay-tls-data:/data -v nvda-replay-tls-config:/config "$image"
systemctl is-active nvda-replay-setup.service
