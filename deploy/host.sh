#!/bin/bash
# Run as root on the dedicated Ubuntu host after installing Docker and Compose.
set -euo pipefail
revision=${1:?Pass the full verified Git commit SHA}
cd /opt/nvda/repo
git fetch origin
git checkout "$revision"
if [ ! -f .env ]; then
  umask 077
  python3 - <<'PY'
from pathlib import Path
import secrets
text = Path('.env.example').read_text().replace('change-this-private-password', secrets.token_urlsafe(32))
text = text.replace('GRAFANA_BIND=127.0.0.1', 'GRAFANA_BIND=0.0.0.0')
Path('.env').write_text(text)
PY
fi
chmod 600 .env
if [ ! -x /opt/nvda/dvc/bin/dvc ]; then
  python3 -m venv /opt/nvda/dvc
  /opt/nvda/dvc/bin/pip install -q dvc==3.67.1
fi
/opt/nvda/dvc/bin/dvc pull
export IMAGE_TAG="sha-$revision"
docker compose pull
docker compose up --no-build -d --wait --wait-timeout 180
docker compose ps
printf '%s\n' "$revision" > /opt/nvda/deployed-sha
cp deploy/nvda-uptime.service deploy/nvda-uptime.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now nvda-uptime.timer
systemctl start nvda-uptime.service
