"""Verify an isolated Compose fixture's real Prometheus and Slack alert cycle."""
import json
import subprocess
import time
from datetime import datetime, timezone
from urllib.request import urlopen


def read(port, path):
    with urlopen(f'http://127.0.0.1:{port}{path}', timeout=5) as response:
        return response.read().decode()


def wait(check):
    for _ in range(100):
        value = check()
        if value:
            return value
        time.sleep(1)
    raise TimeoutError(check.__name__)


def alert():
    return next((item for item in json.loads(read(19090, '/api/v1/alerts'))['data']['alerts']
                 if item['labels']['alertname'] == 'NVDADataQualityFailure' and item['state'] == 'firing'), None)


def slack(metric):
    return sum(float(line.split()[-1]) for line in read(19093, '/metrics').splitlines()
               if line.startswith(metric + '{') and 'integration="slack"' in line)


def main():
    active = wait(alert)
    assert 'nvda_data_quality_ok 0.0' in read(18000, '/metrics')
    invalid = json.loads(read(18000, '/prediction/latest'))
    assert invalid['status'] == 'ABSTAINED' and invalid['reason_code'] == 'INVALID_DATA'
    sent = 'alertmanager_notifications_total'
    failed = 'alertmanager_notifications_failed_total'
    wait(lambda: slack(sent) >= 1)
    assert slack(failed) == 0
    fired = slack(sent)
    subprocess.run(['docker', 'compose', '-p', 'nvda-monitoring-drill', 'exec', '-T',
                    'app', 'touch', '/tmp/nvda-repair'], check=True)

    def repaired():
        decision = json.loads(read(18000, '/prediction/latest'))
        if decision['event_id'] == 'repaired' and 'nvda_data_quality_ok 1.0' in read(18000, '/metrics'):
            return decision
        return None

    corrected = wait(repaired)
    assert corrected['status'] == 'PREDICTED'
    wait(lambda: not alert())
    wait(lambda: slack(sent) > fired)
    assert slack(failed) == 0
    print(json.dumps({'timestamp_utc': datetime.now(timezone.utc).isoformat(), 'isolated_fixture': True,
                      'invalid_decision': invalid, 'corrected_decision': corrected, 'prometheus_firing_alert': active,
                      'alert_cleared': True, 'slack_successful_notifications': slack(sent), 'slack_failures': 0}))


if __name__ == '__main__':
    main()
