#!/usr/bin/env python3
"""
Le Mans Ultimate -> ESP32-C3 flag display bridge, using the lmu-socket plugin.

The plugin (LeMansUltimateTelemetryPlugin.dll) sends LMU's raw scoring data
as JSON over UDP to 127.0.0.1:5000. This script listens there, decides the
flag and sends it to the ESP32 over USB serial:
OFF, GREEN, YELLOW, BLUE, BLUE_SOLID, RED, SC, CHEQ,
or two flags at once such as YELLOW+BLUE_SOLID (split display).

Usage:
    python3 lmu_flags_udp.py                     # run the bridge
    python3 lmu_flags_udp.py --port /dev/ttyACM1 # other serial port
    python3 lmu_flags_udp.py --dump              # print flag values on change, no serial
    python3 lmu_flags_udp.py --blue-blink        # flashing blue flag instead of solid
    python3 lmu_flags_udp.py --split             # yellow and blue at once: split display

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
# mSectorFlag entry that means "local yellow in this sector" (11 = clear)
YELLOW_SECTOR_VALUES = {1}
BLUE_FLAG_VALUE = 6     # per-car mFlag: 0 = green, 6 = blue (rFactor 2 API)
# Yellow flags (only yellows the game itself has set):
#   "sector" = your current sector's game flag is yellow, or the game marks you
#              as under yellow (default: follows the game's own flags, like the in-car display)
#   "ahead"  = guesses the car causing it and only shows it if that car is you or ahead
#              of you (older behaviour, use --yellow-mode ahead)
#   "near"   = your sector is yellow AND the slowest car in it is you or within
#              YELLOW_NEAR_DIST metres ahead (test of the in-car 100-200 m rule)
YELLOW_MODE = "sector"
YELLOW_NEAR_DIST = 200     # metres ahead of you for "near" mode
YELLOW_LOOKAHEAD = 1000    # metres ahead of you that matter ("ahead" mode)
SLOW_SPEED = 10.0          # m/s: a car slower than this in a yellow sector is the cause
# Yellow and blue at the same time: split the display in two (--split)
# instead of showing only the yellow
SPLIT_FLAGS = False
# Green after a yellow, SC or red ends (seconds). After a race start, green stays
# on until you leave sector 1, like the in-car display.
GREEN_SHOW = 3
# Chequered flag: shown once the session is over and you are this close
# to the line, and for CHEQ_SHOW_AFTER seconds after you cross it
CHEQ_APPROACH_DIST = 300   # metres before the line
CHEQ_SHOW_AFTER = 15       # seconds
# Blue flag: solid (like the in-car light) or flashing (like trackside panels).
# Can also be switched on with --blue-blink
BLUE_BLINK = False
# ------------------------------------------------------------------------

# mGamePhase (rFactor 2 API)
PHASE_PRE_RACE = {0, 1, 2, 4}     # before session, recon, grid walk, countdown
PHASE_FORMATION = {3}             # formation lap: the in-car display shows SC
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


def car_speed(car):
    vel = car.get("mLocalVel")
    try:
        if isinstance(vel, list):
            return sum(float(x) ** 2 for x in vel) ** 0.5
        if isinstance(vel, dict):
            return sum(float(vel.get(k, 0)) ** 2 for k in ("x", "y", "z")) ** 0.5
    except (TypeError, ValueError):
        pass
    return None


def incident_in_sector(info, player, vehicles, sector):
    """Slowest car in a sector (you included): (car, metres ahead of you), or None.
    Estimates where the incident is; the game does not publish that position."""
    track_len = info.get("mLapDist")
    player_dist = player.get("mLapDist")
    if not isinstance(player_dist, (int, float)):
        return None
    best = None
    for car in vehicles:
        if SECTOR_NUMBER.get(car.get("mSector")) != sector:
            continue
        if car.get("mInPits") is True or car.get("mInGarageStall") is True:
            continue
        speed = car_speed(car)
        if speed is None or speed >= SLOW_SPEED or not isinstance(car.get("mLapDist"), (int, float)):
            continue
        if best is None or speed < best[1]:
            best = (car, speed)
    if best is None:
        return None
    car = best[0]
    if car is player or car.get("mIsPlayer") is True:
        return car, 0.0
    ahead = car["mLapDist"] - player_dist
    if isinstance(track_len, (int, float)) and track_len > 0:
        ahead %= track_len
    return car, ahead


def yellow_for_player(info, player, vehicles):
    """Returns a short description of the yellow that applies to you, or None."""
    # mIndividualPhase 10 = your car is under yellow (per-car signal, as in the lmu-pitwall repo)
    if player.get("mIndividualPhase") == 10:
        return "player under yellow (phase 10)"
    if player.get("mUnderYellow") is True:
        return "player under yellow"
    sector = SECTOR_NUMBER.get(player.get("mSector"))
    if not sector:
        return None
    yellow_sectors = {s for s in (1, 2, 3) if sector_flag(info, s) in YELLOW_SECTOR_VALUES}
    if not yellow_sectors:
        return None

    if YELLOW_MODE == "near":
        if sector not in yellow_sectors:
            return None
        pos = incident_in_sector(info, player, vehicles, sector)
        if pos and pos[1] <= YELLOW_NEAR_DIST:
            return f"incident {pos[1]:.0f} m ahead (sector {sector})"
        return None

    if YELLOW_MODE == "sector":
        return f"sector {sector}" if sector in yellow_sectors else None

    # "ahead": in each yellow sector the slowest car is the cause (this can be you).
    # Show the yellow if that car is you or within YELLOW_LOOKAHEAD ahead of you.
    track_len = info.get("mLapDist")
    player_dist = player.get("mLapDist")
    if not isinstance(player_dist, (int, float)):
        return None
    causes = {}
    for car in vehicles:
        car_sector = SECTOR_NUMBER.get(car.get("mSector"))
        if car_sector not in yellow_sectors:
            continue
        if car.get("mInPits") is True or car.get("mInGarageStall") is True:
            continue
        speed = car_speed(car)
        if speed is None or speed >= SLOW_SPEED or not isinstance(car.get("mLapDist"), (int, float)):
            continue
        if car_sector not in causes or speed < causes[car_sector][1]:
            causes[car_sector] = (car, speed)

    for car_sector, (car, speed) in causes.items():
        if car is player or car.get("mIsPlayer") is True:
            return f"you are the cause (sector {car_sector})"
        ahead = car["mLapDist"] - player_dist
        if isinstance(track_len, (int, float)) and track_len > 0:
            ahead %= track_len
        if 0 <= ahead <= YELLOW_LOOKAHEAD:
            return f"{car.get('mDriverName')} {speed:.0f} m/s, {ahead:.0f} m ahead (sector {car_sector})"
    # Your sector is yellow but no slow car was found in it: show it to be safe
    if sector in yellow_sectors and sector not in causes:
        return f"sector {sector}, cause not found"
    return None


class StartTracker:
    """Follows your own car's phase, so multi-class starts work:
    formation until your class gets the green, then green until you leave sector 1."""

    def __init__(self):
        self.formation = False
        self.start_green = False

    def update(self, info, player):
        indiv = player.get("mIndividualPhase") if player else None
        sector = SECTOR_NUMBER.get(player.get("mSector")) if player else None
        is_race = info.get("mSession", 0) >= 10
        if indiv in PHASE_FORMATION or info.get("mGamePhase") in PHASE_FORMATION:
            self.formation = True
        elif indiv == 5 and self.formation:
            self.formation = False
            self.start_green = is_race
        elif indiv is not None and indiv not in (5, 9, 10):  # 10 = under yellow, not a formation change
            self.formation = False
        if self.start_green and (sector != 1 or indiv != 5):
            self.start_green = False


start_tracker = StartTracker()


def decide(info, player, vehicles=()):
    """Returns (flag, details) for one scoring update."""
    phase = info.get("mGamePhase")
    yellow_state = info.get("mYellowFlagState", 0)
    details = {
        "phase": phase,
        "yellowFlagState": yellow_state,
        "sectorFlag": info.get("mSectorFlag"),
    }

    start_tracker.update(info, player)
    if player is not None:
        details["player.mIndividualPhase"] = player.get("mIndividualPhase")
    details["session"] = info.get("mSession")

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
        # otherwise: last lap still running, normal flags below.
        # The game reuses the sector flags at the end of a session, so no yellows here.
    if phase in PHASE_PRE_RACE:
        return "OFF", details
    if start_tracker.formation:
        return "SC", details  # your class is still on the formation lap

    if player is None:
        return "GREEN", details

    sector = SECTOR_NUMBER.get(player.get("mSector"))
    details.update({
        "player.mSector": player.get("mSector"),
        "player.mFlag": player.get("mFlag"),
        "player.mUnderYellow": player.get("mUnderYellow"),
        "player.mIndividualPhase": player.get("mIndividualPhase"),
    })

    flags = []
    # Log where the slowest car in your yellow sector is, in every mode, to test the 'near' rule
    if sector and sector_flag(info, sector) in YELLOW_SECTOR_VALUES:
        pos = incident_in_sector(info, player, vehicles, sector)
        if pos:
            car, ahead = pos
            details["incident_ahead_m"] = round(ahead / 10) * 10  # 10 m steps, fewer log lines
            details["incident_car"] = "you" if car is player else car.get("mDriverName")
    if phase not in PHASE_OVER:
        cause = yellow_for_player(info, player, vehicles)
        if cause:
            details["yellow"] = cause
            flags.append("YELLOW")
    if player.get("mFlag") == BLUE_FLAG_VALUE:
        flags.append("BLUE")

    if not flags:
        return ("START_GREEN" if start_tracker.start_green else "GREEN"), details
    if len(flags) == 2 and SPLIT_FLAGS:
        return "YELLOW+BLUE", details
    return flags[0], details  # yellow wins over blue


# Flags after which "track clear" (green) is shown
CLEARS_TO_GREEN = {"YELLOW", "SC", "RED"}


class DisplayState:
    """Turns the game flag into what the panel shows.
    Green: GREEN_SHOW seconds after a yellow / SC / red ends or a session goes green,
    and during START_GREEN (race start, first sector). After a blue flag: dark."""

    def __init__(self):
        self.prev_raw = "OFF"
        self.prev_display = "OFF"
        self.green_until = 0.0

    def update(self, raw_flag):
        now = time.monotonic()
        if raw_flag == "HOLD":
            return self.prev_display
        if raw_flag == "START_GREEN":
            display = "GREEN"
        elif raw_flag == "GREEN":
            cleared = any(p in CLEARS_TO_GREEN for p in self.prev_display.split("+"))
            session_start = self.prev_display == "OFF" and self.prev_raw == "OFF"
            if cleared or session_start:
                self.green_until = now + GREEN_SHOW
            display = "GREEN" if now < self.green_until else "OFF"
        else:
            display = raw_flag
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
            flag, details = decide(info, find_player(vehicles), vehicles)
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
        if not BLUE_BLINK:
            display = "+".join("BLUE_SOLID" if p == "BLUE" else p for p in display.split("+"))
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
    parser.add_argument("--split", action="store_true", help="show yellow and blue at once on a split display")
    parser.add_argument("--yellow-mode", choices=("sector", "near", "ahead"), help="which yellows to show")
    args = parser.parse_args()
    global BLUE_BLINK, SPLIT_FLAGS, YELLOW_MODE
    BLUE_BLINK = BLUE_BLINK or args.blue_blink
    SPLIT_FLAGS = SPLIT_FLAGS or args.split
    YELLOW_MODE = args.yellow_mode or YELLOW_MODE

    if not args.dump and serial is None:
        sys.exit("pyserial is missing: sudo pacman -S python-pyserial")
    try:
        run(args.port, args.dump, args.log or None)
    except KeyboardInterrupt:
        print("\nStopped")


if __name__ == "__main__":
    main()