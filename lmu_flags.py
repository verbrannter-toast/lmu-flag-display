#!/usr/bin/env python3
"""
Le Mans Ultimate -> ESP32-C3 flag display bridge.

Reads LMU's built-in REST API (http://localhost:6397) and sends the current
flag to the ESP32 over USB serial: OFF, GREEN, YELLOW, BLUE, RED, SC, CHEQ.

Usage:
    python3 lmu_flags.py                     # run the bridge
    python3 lmu_flags.py --port /dev/ttyACM1 # other serial port
    python3 lmu_flags.py --dump              # print raw API values on change, no serial
    python3 lmu_flags.py --log ''            # don't write lmu_flags.log

Needs: pyserial  (CachyOS: sudo pacman -S python-pyserial)

The meaning of some LMU values is not officially documented. The constants
below follow rFactor 2 conventions (LMU uses the same engine). Run --dump
during a session with a yellow flag / blue flag / safety car to confirm them,
and adjust the sets if needed.
"""

import argparse
import json
import sys
import time
import urllib.request

try:
    import serial
except ImportError:
    serial = None

API = "http://localhost:6397"
SEND_INTERVAL = 0.25  # seconds; the ESP turns off after 5 s without data

# --- Values to verify with --dump ---------------------------------------
YELLOW_SECTOR_VALUES = {1, "1", "YELLOW"}   # sectorFlag entry meaning "local yellow"
BLUE_FLAG_VALUES = {6, "6", "BLUE"}         # per-car "flag" meaning blue flag
# rFactor 2 numeric game phases
PHASE_PRE_RACE = {0, 1, 2, 3, 4}  # before session .. countdown
PHASE_GREEN = {5}
PHASE_FCY = {6}                   # full course yellow / safety car
PHASE_STOPPED = {7}               # red flag
PHASE_OVER = {8}                  # session over
# ------------------------------------------------------------------------


def api_get(path):
    try:
        with urllib.request.urlopen(API + path, timeout=0.5) as resp:
            return json.load(resp)
    except Exception:
        return None


def classify_phase(phase):
    """Returns 'pre', 'green', 'fcy', 'red', 'over' or None (unknown)."""
    if phase is None:
        return None
    if isinstance(phase, (int, float)):
        p = int(phase)
        if p in PHASE_PRE_RACE:
            return "pre"
        if p in PHASE_GREEN:
            return "green"
        if p in PHASE_FCY:
            return "fcy"
        if p in PHASE_STOPPED:
            return "red"
        if p in PHASE_OVER:
            return "over"
        return None
    # String form, e.g. "GPHASE_GREEN"
    s = str(phase).upper()
    if "FULL_COURSE" in s or "FCY" in s or "YELLOW" in s:
        return "fcy"
    if "STOP" in s or "RED" in s:
        return "red"
    if "OVER" in s or "END" in s or "CHECKER" in s:
        return "over"
    if "GREEN" in s:
        return "green"
    if any(k in s for k in ("BEFORE", "RECON", "GRID", "FORMATION", "COUNTDOWN")):
        return "pre"
    return None


def fcy_active(yellow_flag_state):
    """yellowFlagState is 0 (or NONE) when there is no full course yellow."""
    if yellow_flag_state is None:
        return False
    if isinstance(yellow_flag_state, (int, float)):
        return int(yellow_flag_state) > 0
    s = str(yellow_flag_state).upper()
    return s not in ("", "0", "-1", "NONE", "INVALID")


def find_player(standings):
    if isinstance(standings, dict):
        standings = standings.get("vehicles") or standings.get("standings") or []
    if not isinstance(standings, list):
        return None
    for car in standings:
        if isinstance(car, dict) and (car.get("player") is True or car.get("isPlayer") is True):
            return car
    return None


def local_yellow(sector_flag):
    """True if any sector shows a local yellow."""
    if sector_flag is None:
        return False
    flags = sector_flag if isinstance(sector_flag, list) else [sector_flag]
    return any(f in YELLOW_SECTOR_VALUES or str(f).upper() in YELLOW_SECTOR_VALUES for f in flags)


def read_game():
    """Reads the API once. Returns (flag, raw) where raw holds the values used."""
    info = api_get("/rest/watch/sessionInfo")
    if not isinstance(info, dict):
        return "OFF", None  # game not running or not in a session

    player = find_player(api_get("/rest/watch/standings")) or {}
    raw = {
        "gamePhase": info.get("gamePhase"),
        "yellowFlagState": info.get("yellowFlagState"),
        "sectorFlag": info.get("sectorFlag"),
        "player.flag": player.get("flag"),
        "player.underYellow": player.get("underYellow"),
        "player.sector": player.get("sector"),
        "player.finishStatus": player.get("finishStatus"),
    }

    phase = classify_phase(raw["gamePhase"])
    if phase == "red":
        return "RED", raw
    if phase == "fcy" or fcy_active(raw["yellowFlagState"]):
        return "SC", raw
    if phase == "over":
        return "CHEQ", raw
    if phase == "pre":
        return "OFF", raw

    flag = raw["player.flag"]
    if flag in BLUE_FLAG_VALUES or str(flag).upper() in BLUE_FLAG_VALUES:
        return "BLUE", raw

    if local_yellow(raw["sectorFlag"]) or raw["player.underYellow"] is True:
        return "YELLOW", raw

    return "GREEN", raw


# Flags after which "track clear" (green) is shown
CLEARS_TO_GREEN = {"YELLOW", "SC", "RED"}


class DisplayState:
    """Turns the raw game flag into what the panel should show.

    Green is only shown when a yellow / SC / red ends, or when the
    session goes green from a dark panel (race start). After a blue
    flag the panel just goes dark, like a marshal lowering the flag.
    """

    def __init__(self):
        self.prev_raw = "OFF"
        self.prev_display = "OFF"

    def update(self, raw_flag):
        if raw_flag != "GREEN":
            display = raw_flag
        elif self.prev_display in CLEARS_TO_GREEN or self.prev_display == "GREEN":
            display = "GREEN"
        elif self.prev_display == "OFF" and self.prev_raw == "OFF":
            display = "GREEN"  # session start
        else:
            display = "OFF"
        self.prev_raw = raw_flag
        self.prev_display = display
        return display


def log_raw(logfile, raw, flag):
    line = time.strftime("%H:%M:%S") + " " + json.dumps(raw) + " -> " + flag
    if logfile:
        with open(logfile, "a") as f:
            f.write(line + "\n")
    return line


def dump_loop():
    print("Printing LMU values whenever they change (Ctrl+C to stop)\n")
    last = None
    while True:
        flag, raw = read_game()
        if raw is None:
            if last != "unreachable":
                print("API not reachable - is LMU running and in a session?")
                last = "unreachable"
        elif raw != last:
            print(log_raw(None, raw, flag))
            last = raw
        time.sleep(0.25)


def open_serial(port):
    ser = serial.Serial()
    ser.port = port
    ser.baudrate = 115200
    ser.timeout = 0
    ser.write_timeout = 1
    # Keep DTR/RTS low so opening the port doesn't reset the ESP32-C3
    ser.dtr = False
    ser.rts = False
    ser.open()
    return ser


def bridge_loop(port, logfile):
    ser = None
    state = DisplayState()
    last_display = None
    last_raw = None
    print(f"Bridge running, sending to {port} (Ctrl+C to stop)")
    if logfile:
        print(f"Logging raw game values to {logfile}")
    while True:
        if ser is None:
            try:
                ser = open_serial(port)
                print(f"Connected to {port}")
            except Exception as e:
                print(f"Cannot open {port}: {e} - retrying in 3 s")
                time.sleep(3)
                continue

        game_flag, raw = read_game()
        display = state.update(game_flag)

        if raw is not None and raw != last_raw:
            log_raw(logfile, raw, game_flag)
            last_raw = raw
        if display != last_display:
            print(time.strftime("%H:%M:%S"), display)
            last_display = display

        try:
            ser.write((display + "\n").encode())
        except Exception as e:
            print(f"Serial error: {e} - reconnecting")
            try:
                ser.close()
            except Exception:
                pass
            ser = None

        time.sleep(SEND_INTERVAL)


def main():
    parser = argparse.ArgumentParser(description="LMU flag display bridge")
    parser.add_argument("--port", default="/dev/ttyACM0", help="serial port of the ESP32")
    parser.add_argument("--dump", action="store_true", help="print raw API values instead of sending")
    parser.add_argument("--log", default="lmu_flags.log",
                        help="file for raw game values while bridging ('' to disable)")
    args = parser.parse_args()

    try:
        if args.dump:
            dump_loop()
        else:
            if serial is None:
                sys.exit("pyserial is missing: sudo pacman -S python-pyserial")
            bridge_loop(args.port, args.log or None)
    except KeyboardInterrupt:
        print("\nStopped")


if __name__ == "__main__":
    main()