# lmu-flag-display
 
A small flag display for sim racing rigs: an 8x8 RGB LED panel driven by an ESP32-C3
that shows the flags from Le Mans Ultimate in real time. Built for and tested on
Linux (CachyOS with Proton).
 
| Flag | Display |
|---|---|
| Yellow (local) | flashing yellow |
| Blue | solid blue (optionally flashing) |
| Safety car / full course yellow | flashing yellow "SC" |
| Red | solid red |
| Chequered | chequered pattern, as you approach the line |
| Green | 3 seconds after a yellow, SC or red ends, then dark |
 
The panel stays dark while the track is clear, like the light in a real car.
 
## How it works
 
```
Le Mans Ultimate ──UDP──► lmu_flags_udp.py ──USB serial──► ESP32-C3 ──► 8x8 LED panel
   (lmu-socket plugin)      (decides the flag)              (draws it)
```
 
1. The [lmu-socket](https://gitlab.com/pitpipe/lmu-socket) plugin runs inside the game
   and sends LMU's scoring data as JSON over UDP to `127.0.0.1:5000`.
2. `lmu_flags_udp.py` reads it, decides which flag applies to your car and sends a short
   command (`YELLOW`, `BLUE_SOLID`, `SC`, ...) to the ESP32 several times per second.
3. The ESP32 draws the flag. If it gets no command for 5 seconds, the panel turns off.
 
## Hardware
 
- ESP32-C3 Supermini
- 8x8 WS2812 LED panel (e.g. CJMCU-64)
- 330 Ω resistor (anything from 220 to 470 Ω works)
- Optional: 470–1000 µF capacitor (6.3 V or more) across the panel's 5V and GND
- Optional: a 3D-printed diffuser (white PLA/PETG, 0.6–0.8 mm, 100 % infill) and a black grid to prevent bleeding light into other "pixels"
 
### Wiring
 
Solder to the **input** side of the panel (DIN). The DOUT side is only for chaining more panels.
 
```
ESP32-C3 GPIO4 ──[330 Ω]── DIN
ESP32-C3 5V    ─────────── +5V
ESP32-C3 GND   ─────────── GND
```
 
Powered from USB is fine: the firmware limits the panel to 400 mA.
 
## Setup
 
### 1. Firmware
 
1. Install the Arduino IDE, the ESP32 board package and the **FastLED** library (latest version).
2. Board: **ESP32C3 Dev Module** (or "Nologo ESP32C3 Super Mini").
   Set **Tools → USB CDC On Boot → Enabled**.
3. Optional: upload `firmware/flag_matrix_test` first. It walks through all pixels and colours
   and shows "SC", so you can check the wiring and orientation.
4. Upload `firmware/flag_display`. If the text appears mirrored or upside down,
   change `FLIP_X` / `FLIP_Y` at the top of the sketch.
5. **Press RESET on the ESP32 after every upload**, otherwise it stays in download mode.
 
To test without the game, open the Serial Monitor (115200 baud, line ending "Newline")
and type `YELLOW`, `SC`, `CHEQ` and so on.
 
### 2. Game plugin
 
Close Le Mans Ultimate and run:
 
```bash
./install.sh
```
 
It finds the game in your Steam libraries (or pass the folder:
`./install.sh "/path/to/Le Mans Ultimate"`), downloads the latest lmu-socket release,
checks its checksum, copies it to `Plugins/` and enables it in
`UserData/player/CustomPluginVariables.JSON` (a backup is kept as `.bak`).
 
Then in the game: **Settings → Gameplay → Enable Plugins → On**, and restart LMU.
 
### 3. Bridge
 
Needs Python 3 and pyserial:
 
```bash
sudo pacman -S python-pyserial   # Arch / CachyOS
# or: pip install pyserial
```
 
Start it before or while the game runs: (If you want to start the script automatically when launching LMU read [how to set up automatic launch](#automatic-launch))
 
```bash
python3 lmu_flags_udp.py
```
 
| Option | Effect |
|---|---|
| `--port /dev/ttyACM1` | other serial port (default `/dev/ttyACM0`) |
| `--blue-blink` | flashing blue flag instead of solid |
| `--split` | show yellow and blue at the same time on a split display |
| `--yellow-mode sector` | show a yellow whenever your sector is yellow, like the game's HUD (default `ahead`) |
| `--dump` | print the raw flag values whenever they change, without the ESP32 |
| `--log ''` | don't write `lmu_flags.log` |
 
More settings are at the top of the script, e.g. `CHEQ_APPROACH_DIST` (how far before
the line the chequered flag appears) and `YELLOW_LOOKAHEAD` (how far ahead a yellow counts).
Whether the split display uses left/right or top/bottom halves is set in the firmware
(`SPLIT_TOP_BOTTOM`).

## Automatic launch alongside LMU

1. Make `lmu-launch.sh` executable:
```bash
chmod +x lmu-launch.sh
```

In Steam, open `Le Mans Ultimate > Properties > Launch Options` and enter the full path, followed by %command%:

e.g. `/home/youruser/path/to/lmu-flag-display/lmu-launch.sh %command%`

If the path contains spaces, put it in quotes.
 
## How flags are decided
 
In order of priority:
 
1. **Red**: the session is stopped.
2. **SC**: full course yellow / safety car phase.
3. **Chequered**: the session is over and you are within 300 m of the line, or crossed it
   less than 15 seconds ago. Dark on the cool-down lap.
4. **Blue**: the game shows your car a blue flag.
5. **Yellow**: a local yellow in your current sector or the next one, or your car is under yellow.
6. **Green**: only right after a yellow, SC or red ends, or when the session goes green.
 
While the game is paused, the last flag stays on.
 
## Troubleshooting
 
**Panel stays dark after uploading**: press RESET on the ESP32.
 
**Serial Monitor shows nothing**: enable *USB CDC On Boot* and upload again.
 
**`Permission denied` on `/dev/ttyACM0`**: add yourself to the serial group and log in again:
 
```bash
sudo usermod -aG uucp $USER
```
 
**`--dump` receives nothing from the game**
- Check that the plugin host runs while you're in a session:
  `ps aux | grep -i pluginsadapter`
- Check that the settings file is valid JSON (running `./install.sh` again repairs it):
  ```bash
  python3 -m json.tool "/path/to/Le Mans Ultimate/UserData/player/CustomPluginVariables.JSON"
  ```
- Only one program can listen on UDP port 5000. If you also use PitPipe, set
  `"broadcast": 1` in the plugin's section.
 
## Repository layout
 
```
firmware/flag_display/flag_display.ino         ESP32 firmware
firmware/flag_matrix_test/flag_matrix_test.ino test sketch for wiring and orientation
lmu_flags_udp.py                               bridge: game → ESP32
install.sh                                     installs and enables the game plugin
```
 
## Credits
 
Game data comes from [lmu-socket](https://gitlab.com/pitpipe/lmu-socket) by pitpipe,
the data source of [PitPipe](https://feederleicht.online/pit-pipe). The plugin is not
part of this repository; `install.sh` downloads it from its releases.
 
## License
 
<!-- Add a LICENSE file and name it here, e.g. MIT. -->
 