#!/usr/bin/env python3
import re
import json
import requests
import traceback
from datetime import datetime

# --------- CONFIG ----------
ECU_IP = "192.168.1.11" #APS ECU-C address
ECU_URL = f"http://{ECU_IP}/cgi-bin/parameters" #ecu adresss for real time data scrub

PV_KEY = "xxxxxx" #API key here
PV_SID = "xxxx" #Service ID here
PV_URL = "https://pvoutput.org/service/r2/addstatus.jsp"

# Use a persistent path (avoid /tmp if you want it to survive reboots)
STATE_FILE = "/home/ubuntu/Documents/ecu3_pvoutput_state.json"   # <-- change path if needed
TIMEOUT_S = 10
# ---------------------------

def log(msg):
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | {msg}", flush=True)

def parse_ecu_html(html: str):
    # Matches "158&nbsp;W" anywhere in the HTML
    watts = [int(x) for x in re.findall(r"(\d+)\s*&nbsp;W", html)]
    total_w = sum(watts) if watts else 0

    # Matches timestamp like "2026-01-06 15:01:02"
    m = re.search(r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})", html)
    ecu_dt = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S") if m else None

    return total_w, ecu_dt, len(watts)

def load_state():
    try:
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except Exception:
        # If the state file gets corrupted, start fresh
        return {}

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)

def parse_state_ts(ts: str):
    """
    State timestamps stored like: 2026-01-06T08:40:00
    Tolerates microseconds if present.
    Works on older Python (no fromisoformat).
    """
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        ts2 = ts.split(".")[0]
        return datetime.strptime(ts2, "%Y-%m-%dT%H:%M:%S")

def main():
    log("START")

    # Fetch ECU
    log(f"Fetching ECU: {ECU_URL}")
    r = requests.get(ECU_URL, timeout=TIMEOUT_S)
    log(f"ECU HTTP {r.status_code} (len={len(r.text)})")
    r.raise_for_status()

    total_w, ecu_dt, n = parse_ecu_html(r.text)
    now = ecu_dt or datetime.now()
    log(f"Parsed readings={n} total_power={total_w}W ecu_time={now.strftime('%Y-%m-%d %H:%M:%S')}")

    # State / integration
    state = load_state()
    today = now.strftime("%Y%m%d")
    if state.get("day") != today:
        log("New day — reset energy")
        state = {"day": today, "last_ts": None, "wh_today": 0.0}

    last_ts_str = state.get("last_ts")
    last_dt = parse_state_ts(last_ts_str) if last_ts_str else None

    if last_dt:
        dt_s = (now - last_dt).total_seconds()
        if 0 < dt_s < 3600:
            wh_add = (total_w * dt_s) / 3600.0
            state["wh_today"] += wh_add
            log(f"Integrated +{wh_add:.2f} Wh over {dt_s:.0f}s (wh_today={state['wh_today']:.2f})")
        else:
            log(f"Skipping integration (dt_s={dt_s:.0f})")

    # Store timestamp in a stable format (no microseconds)
    state["last_ts"] = now.strftime("%Y-%m-%dT%H:%M:%S")

    v1_wh = int(round(state["wh_today"]))
    v2_w = int(total_w)

    # Do not send when power is zero
    if v2_w == 0:
        log("Power is 0 W — skipping PVOutput upload")
        save_state(state)
        log("DONE (skipped upload)")
        return 0

    if not PV_SID.isdigit():
        log(f"ERROR: PV_SID is not numeric (current: {PV_SID})")
        save_state(state)
        return 2

    payload = {
        "key": PV_KEY,
        "sid": PV_SID,
        "d": now.strftime("%Y%m%d"),
        "t": now.strftime("%H:%M"),
        "v1": str(v1_wh),
        "v2": str(v2_w),
    }

    log(f"Uploading PVOutput v2={v2_w}W v1={v1_wh}Wh d={payload['d']} t={payload['t']}")
    pr = requests.get(PV_URL, params=payload, timeout=TIMEOUT_S)
    log(f"PVOutput HTTP {pr.status_code} body={pr.text[:200]!r}")
    pr.raise_for_status()

    save_state(state)
    log("DONE OK")
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        log("FATAL EXCEPTION:")
        log(traceback.format_exc())
        raise
