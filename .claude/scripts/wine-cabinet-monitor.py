#!/usr/bin/env python3
"""
wine-cabinet-monitor.py — Monitor wine cabinet temperatures via ecobee API.

Reads Left and Right Wine Cabinet sensor temperatures. If either exceeds
the alert threshold (default: 65°F), sends an iMessage alert.

This runs as a scheduled job. Requires ecobee credentials:
    .instar/state/ecobee-api-key.txt
    .instar/state/ecobee-tokens.json

Run manually:
    python3 wine-cabinet-monitor.py           # check and alert if needed
    python3 wine-cabinet-monitor.py --status  # just print current temps
"""

import sys
import os
import json
import subprocess
import time
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

STATE_DIR = os.path.join(SCRIPT_DIR, '../../.instar/state')
ALERT_STATE_FILE = os.path.join(STATE_DIR, 'wine-cabinet-alert-state.json')

# Temperature threshold in °F — above this triggers an alert
ALERT_THRESHOLD_F = 65.0
# Don't re-alert unless the last alert was more than this many seconds ago
ALERT_COOLDOWN_SECONDS = 3600  # 1 hour

USER_PHONE = os.environ.get('USER_PHONE', '')

# Wine sensor keywords — matched against sensor names (case-insensitive)
# Only the two in-cabinet sensors. The 'Wine Closet' thermostat itself sits outside the
# cabinets (reads ~66°F normally) and must NOT trigger the alert.
WINE_SENSOR_KEYWORDS = ['wine cabinet']


def find_wine_sensors(sensor_data: list) -> list:
    """Extract wine cabinet sensors from ecobee sensor data."""
    wine_sensors = []
    for thermostat in sensor_data:
        thermostat_name = thermostat.get('thermostat', '')
        for sensor in thermostat.get('sensors', []):
            name = sensor.get('name', '').lower()
            t_name = thermostat_name.lower()
            if any(k in name for k in WINE_SENSOR_KEYWORDS):
                if sensor.get('temperature_f') is not None:
                    wine_sensors.append({
                        'name': sensor['name'],
                        'thermostat': thermostat_name,
                        'temperature_f': sensor['temperature_f'],
                        'temperature_c': sensor.get('temperature_c'),
                    })
    return wine_sensors


# --- Garage wine-closet larder: "door left open" proxy -------------------------------
# ecobee's data feed does not include the closet's door sensor (only HomeKit sees it), so we
# infer an open door: the cooling runs non-stop, or the closet sits well above its setpoint.
# the owner 2026-11-14: an open door wastes energy cooling the garage.
LARDER_THERMOSTAT_KEY = 'wine  closet'
# 2026-11-14: a runtime-only rule (90 min non-stop) false-alarmed at 17:00 with the door SHUT —
# long cooling cycles are normal on warm afternoons. Runtime alone now only counts after 6h.
COOLING_ON_ALERT_S = 6 * 3600
ABOVE_SETPOINT_F = 3.0                # closet this far above its cool setpoint ...
ABOVE_SETPOINT_ALERT_S = 60 * 60      # ... for this long → likely open
LARDER_RENOTIFY_S = 6 * 3600
# Job runs every 30 min; a longer gap between successful checks means downtime, not continuity.
MAX_CHECK_GAP_S = 45 * 60


def check_larder_door(sensor_data: list) -> None:
    t = next((x for x in sensor_data if LARDER_THERMOSTAT_KEY in x.get('thermostat', '').lower()), None)
    if not t or t.get('hvac_mode') != 'cool':
        return
    st = load_alert_state()
    now = time.time()
    cooling = any('cool' in e.lower() for e in t.get('equipment_running') or [])
    actual, setp = t.get('actual_f'), t.get('cool_setpoint_f')
    warm = actual is not None and setp is not None and actual >= setp + ABOVE_SETPOINT_F
    # 2026-12-14: the "since" timestamps used to survive downtime (reboots, server restarts, failed
    # reads), so the first check after an outage counted the whole gap as non-stop cooling and fired
    # a false alarm on every restart. Continuity is only proven by back-to-back checks: if the last
    # successful check is older than MAX_CHECK_GAP_S, restart both clocks from now.
    last = st.get('larder_last_check')
    if last is None or now - last > MAX_CHECK_GAP_S:
        st['larder_cooling_since'] = None
        st['larder_warm_since'] = None
    st['larder_last_check'] = now
    st['larder_cooling_since'] = (st.get('larder_cooling_since') or now) if cooling else None
    st['larder_warm_since'] = (st.get('larder_warm_since') or now) if warm else None
    reason = None
    if cooling and now - st['larder_cooling_since'] >= COOLING_ON_ALERT_S:
        reason = f"its cooling has been running non-stop for {int((now - st['larder_cooling_since']) / 60)} minutes"
    elif warm and now - st['larder_warm_since'] >= ABOVE_SETPOINT_ALERT_S:
        reason = f"it's been at {actual:.0f}° for over an hour, above its {setp:.0f}° setting"
    if reason and now - st.get('larder_notified_at', 0) >= LARDER_RENOTIFY_S:
        send_imessage(f"🚪 The garage larder (wine closet) door may be open — {reason}. "
                      "That wastes energy cooling the garage; worth a look.")
        st['larder_notified_at'] = now
        print('Larder door alert sent: ' + reason)
    elif not cooling and not warm and st.get('larder_notified_at'):
        st['larder_notified_at'] = 0
    save_alert_state(st)


def load_alert_state() -> dict:
    try:
        with open(ALERT_STATE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_alert_state(state: dict) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(ALERT_STATE_FILE, 'w') as f:
        json.dump(state, f, indent=2)


def send_imessage(message: str) -> None:
    reply_script = os.path.join(SCRIPT_DIR, 'imessage-reply.sh')
    subprocess.run([reply_script, USER_PHONE, message], check=False)


def run_check(status_only: bool = False) -> dict:
    """Run the temperature check. Returns result dict."""
    # Get current temperatures via ecobee API
    # 2026-11-14: read via the ecobee web login (no developer API key exists for this account)
    ecobee_script = os.path.join(SCRIPT_DIR, 'ecobee-web', 'ecobee-sensors.mjs')
    result = subprocess.run(
        ['node', ecobee_script],
        capture_output=True, text=True, timeout=300,
        cwd=os.path.join(SCRIPT_DIR, '../..')
    )

    if result.returncode != 0:
        error = result.stderr.strip() or 'unknown error'
        print(f'Error reading ecobee: {error}', file=sys.stderr)
        return {'error': error}

    try:
        sensor_data = json.loads(result.stdout)
    except json.JSONDecodeError as e:
        print(f'JSON parse error: {e}', file=sys.stderr)
        return {'error': str(e)}

    wine_sensors = find_wine_sensors(sensor_data)
    if not status_only:
        check_larder_door(sensor_data)

    if not wine_sensors:
        # Fallback: show all sensors
        print('No wine sensors found. All sensor data:', file=sys.stderr)
        print(json.dumps(sensor_data, indent=2), file=sys.stderr)
        return {'error': 'no wine sensors found'}

    now = datetime.utcnow().isoformat() + 'Z'
    reading = {
        'checked_at': now,
        'sensors': wine_sensors,
        'max_temp_f': max(s['temperature_f'] for s in wine_sensors),
    }

    if status_only:
        print(json.dumps(reading, indent=2))
        return reading

    # Check thresholds
    over_threshold = [s for s in wine_sensors if s['temperature_f'] > ALERT_THRESHOLD_F]

    if over_threshold:
        # Check cooldown
        alert_state = load_alert_state()
        last_alert_ts = alert_state.get('last_alert_at', 0)
        seconds_since = time.time() - last_alert_ts

        if seconds_since >= ALERT_COOLDOWN_SECONDS:
            # Send alert
            lines = ['⚠️ Wine cabinet temperature alert!']
            for s in over_threshold:
                lines.append(f"  {s['name']}: {s['temperature_f']:.1f}°F ({s['temperature_c']:.1f}°C)")
            lines.append(f'Threshold: {ALERT_THRESHOLD_F}°F')
            lines.append('Check that the Wine Guardian thermostat is on.')
            send_imessage('\n'.join(lines))
            print(f'Alert sent: {", ".join(s["name"] for s in over_threshold)}')

            # Update state
            alert_state['last_alert_at'] = time.time()
            alert_state['last_alert_temps'] = {s['name']: s['temperature_f'] for s in over_threshold}
            save_alert_state(alert_state)
        else:
            remaining = int(ALERT_COOLDOWN_SECONDS - seconds_since)
            print(f'Temp over threshold but in cooldown ({remaining}s remaining)')
    else:
        # All good — clear alert state if previously alerting
        alert_state = load_alert_state()
        if alert_state.get('last_alert_at'):
            prev_max = max(alert_state.get('last_alert_temps', {}).values() or [0])
            if prev_max > ALERT_THRESHOLD_F:
                # Temperatures normalized — send an "all clear" message
                temps_str = ', '.join(f'{s["name"]}: {s["temperature_f"]:.1f}°F' for s in wine_sensors)
                send_imessage(f'✅ Wine cabinet temperatures back to normal: {temps_str}')
            alert_state['last_alert_at'] = 0
            save_alert_state(alert_state)
        ok_str = ', '.join(f'{s["name"]} {s["temperature_f"]:.1f}°F' for s in wine_sensors)
        print(f'OK: {ok_str}')

    return reading


READ_FAIL_NOTIFY_AFTER_S = 3 * 3600   # tell the owner once reads have failed for 3h straight
READ_FAIL_RENOTIFY_S = 24 * 3600      # then at most once a day


def note_read_failure(error: str) -> None:
    """Never fail silently: the whole point is catching the Wine Guardian being switched off."""
    st = load_alert_state()
    now = time.time()
    st.setdefault('read_fail_since', now)
    st['read_fail_last_error'] = error[:300]
    if (now - st['read_fail_since'] >= READ_FAIL_NOTIFY_AFTER_S
            and now - st.get('read_fail_notified_at', 0) >= READ_FAIL_RENOTIFY_S):
        hours = int((now - st['read_fail_since']) / 3600)
        send_imessage(f"⚠️ I haven't been able to read the wine cabinet sensors for about {hours} hours, "
                      "so the over-65° alert isn't working right now. Most likely ecobee wants a new email code "
                      "or a sign-in. Reply and I'll fix it.")
        st['read_fail_notified_at'] = now
    save_alert_state(st)


def note_read_success() -> None:
    st = load_alert_state()
    if 'read_fail_since' in st:
        if st.get('read_fail_notified_at'):
            send_imessage('✅ Wine cabinet sensors are reading again; the temperature alert is back on.')
        for k in ('read_fail_since', 'read_fail_notified_at', 'read_fail_last_error'):
            st.pop(k, None)
        save_alert_state(st)


if __name__ == '__main__':
    status_only = '--status' in sys.argv
    result = run_check(status_only=status_only)
    if 'error' in result:
        if not status_only:
            note_read_failure(result['error'])
        sys.exit(1)
    if not status_only:
        note_read_success()
