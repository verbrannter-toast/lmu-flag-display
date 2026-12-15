#!/usr/bin/env python3
"""
Le Mans Ultimate -> ESP32-C3 flag display bridge, using the lmu-socket plugin.

The plugin (LeMansUltimateTelemetryPlugin.dll) sends LMU's raw scoring data
as JSON over UDP to 127.0.0.1:5000. This script listens there, decides the
flag and sends it to the ESP32 over USB serial:
OFF, GREEN, YELLOW, BLUE, BLUE_SOLID, RED, SC, CHEQ.

Usage:
    python3 lmu_flags_udp.py                     # run the bridge
    python3 lmu_flags_udp.py --port /dev/ttyACM1 # other serial port
    python3 lmu_flags_udp.py --dump              # print flag values on change, no serial
    python3 lmu_flags_udp.py --blue-blink        # flashing blue flag instead of solid

Needs: pyserial  (CachyOS: sudo pacman -S python-pyserial)
Only one program can listen on UDP 5000 unless the plugin has broadcast=1.
"""

import argparse
import json
import socket
import sys
import time

try:
    import serial
except ImportError:
    serial = None

UDP_ADDR = ("127.0.0.1", 5000)
SEND_INTERVAL = 0.25   # seconds between serial updates
DATA_TIMEOUT = 3.0     # no scoring for this long -> OFF

# --- Values to verify with --dump ---------------------------------------
# mSectorFlag entry that means "local yellow in this sector".
# Clean running showed 11 in the plugin's example data; 1 is the guess for yellow.
YELLOW_SECTOR_VALUES = {1}
BLUE_FLAG_VALUE = 6     # per-car mFlag: 0 = green, 6 = blue (rFactor 2 API)
# Also show a yellow for the sector after the one you're in
YELLOW_INCLUDE_NEXT_SECTOR = True
# Chequered flag: shown once the session is over and you are this close
# to the line, and for CHEQ_SHOW_AFTER seconds after you cross it
CHEQ_APPROACH_DIST = 100   # metres before the line
CHEQ_SHOW_AFTER = 15       # seconds
# Blue flag: solid (like the in-car light) or flashing (like trackside panels).
# Can also be switched on with --blue-blink
BLUE_BLINK = False
# ------------------------------------------------------------------------

# mGamePhase (rFactor 2 API)
PHASE_PRE_RACE = {0, 1, 2, 3, 4}  # before session .. countdown
PHASE_FCY = {6}                   # full course yellow / safety car
PHASE_STOPPED = {7}               # red flag
PHASE_OVER = {8}                  # session over
PHASE_PAUSED = {9}                # paused: keep the last flag

# mSector: 0 = sector 3, 1 = sector 1, 2 = sector 2  ->  sector number 1..3
SECTOR_NUMBER = {1: 1, 2: 2, 0: 3}


class ScoringAssembler:
    """Joins ScoringInfoV01 + its ScoringVehicles chunks into one update."""

    def __init__(self):
        self.info = None
        self.seq = None
        self.chunks = {}

    def feed(self, packet):
        """Returns (info, vehicles) when an update is complete, else None."""
        kind = packet.get("Type")
        if kind == "ScoringInfoV01":
            self.info = packet
            self.seq = packet.get("mScoringSeq")
            self.chunks = {}
            if packet.get("mVehicleChunks", 0) == 0:
                return self.info, []
        elif kind == "ScoringVehicles" and packet.get("mScoringSeq") == self.seq and self.info:
            self.chunks[packet.get("mChunk")] = packet.get("mVehicles", [])
            if len(self.chunks) == packet.get("mChunks"):
                vehicles = [v for i in sorted(self.chunks) for v in self.chunks[i]]
                return self.info, vehicles
        return None


def find_player(vehicles):
    for v in vehicles:
        if v.get("mIsPlayer") is True:
            return v
    return None


def sector_flag(info, sector_number):
    flags = info.get("mSectorFlag") or []
    index = sector_number - 1
    if 0 <= index < len(flags):
        return flags[index]
    return None


_finished_at = None  # when the player crossed the line at the end


def chequered_now(info, player):
    """True while the chequered flag should be visible to the player."""
    global _finished_at
    if player is None:
        return False
    if player.get("mFinishStatus") == 1:          # crossed the line
        if _finished_at is None:
            _finished_at = time.monotonic()
        return time.monotonic() - _finished_at < CHEQ_SHOW_AFTER
    _finished_at = None
    track_len = info.get("mLapDist")
    lap_dist = player.get("mLapDist")
    if not isinstance(track_len, (int, float)) or not isinstance(lap_dist, (int, float)) or track_len <= 0:
        return False
    if player.get("mInPits") is True:
        return False
    return track_len - lap_dist <= CHEQ_APPROACH_DIST


def decide(info, player):
    """Returns (flag, details) for one scoring update."""
    phase = info.get("mGamePhase")
    yellow_state = info.get("mYellowFlagState", 0)
    details = {
        "phase": phase,
        "yellowFlagState": yellow_state,
        "sectorFlag": info.get("mSectorFlag"),
    }

    if phase in PHASE_PAUSED:
        return "HOLD", details
    if phase in PHASE_STOPPED:
        return "RED", details
    if phase in PHASE_FCY or (isinstance(yellow_state, int) and yellow_state > 0):
        return "SC", details
    if phase in PHASE_OVER:
        if player is not None:
            details["player.mFinishStatus"] = player.get("mFinishStatus")
            details["toLine"] = round(info.get("mLapDist", 0) - player.get("mLapDist", 0))
        if chequered_now(info, player):
            return "CHEQ", details
        if player is not None and player.get("mFinishStatus") == 1:
            return "OFF", details  # cool-down lap
        # otherwise: last lap still running, normal flags below
    if phase in PHASE_PRE_RACE:
        return "OFF", details

    if player is None:
        return "GREEN", details

    sector = SECTOR_NUMBER.get(player.get("mSector"))
    details.update({
        "player.mSector": player.get("mSector"),
        "player.mFlag": player.get("mFlag"),
        "player.mUnderYellow": player.get("mUnderYellow"),
        "player.mIndividualPhase": player.get("mIndividualPhase"),
    })

    if player.get("mFlag") == BLUE_FLAG_VALUE:
        return "BLUE", details

    if player.get("mUnderYellow") is True:
        return "YELLOW", details

    if sector:
        check = [sector]
        if YELLOW_INCLUDE_NEXT_SECTOR:
            check.append(sector % 3 + 1)
        for s in check:
            if sector_flag(info, s) in YELLOW_SECTOR_VALUES:
                details["yellowSector"] = s
                return "YELLOW", details

    return "GREEN", details


# Flags after which "track clear" (green) is shown
CLEARS_TO_GREEN = {"YELLOW", "SC", "RED"}


class DisplayState:
    """Green only after a yellow / SC / red, or at session start.
    After a blue flag the panel just goes dark."""

    def __init__(self):
        self.prev_raw = "OFF"
        self.prev_display = "OFF"

    def update(self, raw_flag):
        if raw_flag == "HOLD":
            return self.prev_display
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


def open_udp():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(UDP_ADDR)
    except OSError as e:
        sys.exit(f"Cannot listen on UDP {UDP_ADDR[1]}: {e} (is PitPipe running?)")
    sock.settimeout(0.05)
    return sock


def receive_flags(sock, assembler, last):
    """Reads all waiting packets. Returns the newest (flag, details) or `last`."""
    result = last
    while True:
        try:
            data = sock.recv(65535)
        except socket.timeout:
            return result
        try:
            packet = json.loads(data)
        except ValueError:
            continue
        if packet.get("Type") == "System" and packet.get("Message") in ("End Session", "Unload"):
            result = ("OFF", {"system": packet.get("Message")}, time.monotonic())
            continue
        update = assembler.feed(packet)
        if update:
            info, vehicles = update
            flag, details = decide(info, find_player(vehicles))
            result = (flag, details, time.monotonic())


def open_serial(port):
    ser = serial.Serial()
    ser.port = port
    ser.baudrate = 115200
    ser.timeout = 0
    ser.write_timeout = 1
    ser.dtr = False   # don't reset the ESP32-C3 on open
    ser.rts = False
    ser.open()
    return ser


def run(port, dump, logfile):
    sock = open_udp()
    assembler = ScoringAssembler()
    state = DisplayState()
    latest = ("OFF", {}, 0.0)
    last_details = None
    last_display = None
    ser = None
    next_send = 0.0

    print(f"Listening on UDP {UDP_ADDR[1]}" + ("" if dump else f", sending to {port}") + " (Ctrl+C to stop)")

    while True:
        latest = receive_flags(sock, assembler, latest)
        flag, details, stamp = latest
        if time.monotonic() - stamp > DATA_TIMEOUT:
            flag, details = "OFF", {"status": "no data from LMU"}

        if details != last_details:
            line = time.strftime("%H:%M:%S") + " " + json.dumps(details) + " -> " + flag
            if dump:
                print(line)
            elif logfile:
                with open(logfile, "a") as f:
                    f.write(line + "\n")
            last_details = details

        if dump or time.monotonic() < next_send:
            continue
        next_send = time.monotonic() + SEND_INTERVAL

        display = state.update(flag)
        if display == "BLUE" and not BLUE_BLINK:
            display = "BLUE_SOLID"
        if display != last_display:
            print(time.strftime("%H:%M:%S"), display)
            last_display = display

        if ser is None:
            try:
                ser = open_serial(port)
                print(f"Connected to {port}")
            except Exception as e:
                print(f"Cannot open {port}: {e} - retrying")
                next_send = time.monotonic() + 3
                continue
        try:
            ser.write((display + "\n").encode())
        except Exception as e:
            print(f"Serial error: {e} - reconnecting")
            try:
                ser.close()
            except Exception:
                pass
            ser = None


def main():
    parser = argparse.ArgumentParser(description="LMU flag display bridge (lmu-socket)")
    parser.add_argument("--port", default="/dev/ttyACM0", help="serial port of the ESP32")
    parser.add_argument("--dump", action="store_true", help="print flag values on change, no serial")
    parser.add_argument("--log", default="lmu_flags.log",
                        help="file for raw flag values while bridging ('' to disable)")
    parser.add_argument("--blue-blink", action="store_true", help="flash the blue flag instead of solid")
    args = parser.parse_args()
    global BLUE_BLINK
    BLUE_BLINK = BLUE_BLINK or args.blue_blink

    if not args.dump and serial is None:
        sys.exit("pyserial is missing: sudo pacman -S python-pyserial")
    try:
        run(args.port, args.dump, args.log or None)
    except KeyboardInterrupt:
        print("\nStopped")


if __name__ == "__main__":
    main()