#!/usr/bin/env bash
# Starts the flag display bridge together with Le Mans Ultimate.
#
# Steam → Le Mans Ultimate → Properties → Launch Options:
#   /path/to/lmu-flag-display/lmu-launch.sh %command%
#
# The bridge starts before the game and is stopped when the game exits.
# Its output goes to bridge.out next to this script.

DIR="$(cd "$(dirname "$0")" && pwd)"

# Steam sets library paths and an overlay for the game; keep them away from Python
env -u LD_LIBRARY_PATH -u LD_PRELOAD \
    python3 "$DIR/lmu_flags_udp.py" --log "$DIR/lmu_flags.log" > "$DIR/bridge.out" 2>&1 &
BRIDGE=$!

"$@"
STATUS=$?

kill "$BRIDGE" 2> /dev/null
exit "$STATUS"