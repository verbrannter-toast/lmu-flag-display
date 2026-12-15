// Sim racing flag display - ESP32-C3 Supermini + 8x8 WS2812 panel
// Library: FastLED
//
// Listens on USB serial (115200) for one command per line:
//   OFF, GREEN, YELLOW, BLUE, BLUE_SOLID, RED, SC, CHEQ
// The PC script resends the current state a few times per second.
// If nothing arrives for TIMEOUT_MS, the display turns off.
//
// You can test it by hand in the Arduino Serial Monitor:
// set the line ending to "Newline" and type e.g. YELLOW.

#include <FastLED.h>

// ---------- Settings ----------
#define DATA_PIN       4
#define WIDTH          8
#define HEIGHT         8
#define NUM_LEDS       (WIDTH * HEIGHT)
#define BRIGHTNESS     1      // 0-255
#define MAX_MA         400     // current limit for USB power

#define SERPENTINE     false
#define FLIP_X         false   // set to match your mounting (see test sketch)
#define FLIP_Y         false

#define BLINK_MS       400     // blink speed for waved flags
#define GREEN_SHOW_MS  3000    // green is shown briefly, then the panel goes dark
#define TIMEOUT_MS     5000    // no command for this long -> OFF
// -------------------------------

CRGB leds[NUM_LEDS];

const CRGB COL_YELLOW = CRGB(255, 180, 0);

enum Mode { M_OFF, M_GREEN, M_YELLOW, M_BLUE, M_BLUE_SOLID, M_RED, M_SC, M_CHEQ };

Mode mode = M_OFF;
unsigned long modeSince = 0;
unsigned long lastCommand = 0;
String lineBuf;

const char* SC_BITMAP[HEIGHT] = {
  "........",
  "###..###",
  "#....#..",
  "###..#..",
  "..#..#..",
  "..#..#..",
  "###..###",
  "........"
};

uint16_t XY(uint8_t x, uint8_t y) {
  if (FLIP_X) x = WIDTH - 1 - x;
  if (FLIP_Y) y = HEIGHT - 1 - y;
  if (SERPENTINE && (y & 1)) x = WIDTH - 1 - x;
  return y * WIDTH + x;
}

void fillAll(CRGB color) {
  fill_solid(leds, NUM_LEDS, color);
}

void drawBitmap(const char* rows[HEIGHT], CRGB fg) {
  for (uint8_t y = 0; y < HEIGHT; y++) {
    for (uint8_t x = 0; x < WIDTH; x++) {
      if (rows[y][x] == '#') {
        leds[XY(x, y)] = fg;
      } else {
        leds[XY(x, y)] = CRGB::Black;
      }
    }
  }
}

void drawChequered(bool phase) {
  for (uint8_t y = 0; y < HEIGHT; y++) {
    for (uint8_t x = 0; x < WIDTH; x++) {
      bool white = (((x / 2) + (y / 2)) % 2 == 0) != phase;
      if (white) {
        leds[XY(x, y)] = CRGB::White;
      } else {
        leds[XY(x, y)] = CRGB::Black;
      }
    }
  }
}

bool parseMode(const String& cmd, Mode& out) {
  if (cmd == "OFF")    { out = M_OFF;    return true; }
  if (cmd == "GREEN")  { out = M_GREEN;  return true; }
  if (cmd == "YELLOW") { out = M_YELLOW; return true; }
  if (cmd == "BLUE")   { out = M_BLUE;   return true; }
  if (cmd == "BLUE_SOLID") { out = M_BLUE_SOLID; return true; }
  if (cmd == "RED")    { out = M_RED;    return true; }
  if (cmd == "SC")     { out = M_SC;     return true; }
  if (cmd == "CHEQ")   { out = M_CHEQ;   return true; }
  return false;
}

void setMode(Mode m) {
  // Only restart the timer on a real change, so green shows once per change
  if (m != mode) {
    mode = m;
    modeSince = millis();
  }
}

void readSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      lineBuf.trim();
      lineBuf.toUpperCase();
      Mode m;
      if (lineBuf.length() > 0 && parseMode(lineBuf, m)) {
        setMode(m);
        lastCommand = millis();
      }
      lineBuf = "";
    } else if (lineBuf.length() < 32) {
      lineBuf += c;
    }
  }
}

void render() {
  unsigned long t = millis() - modeSince;
  bool blinkOn = (t / BLINK_MS) % 2 == 0;

  switch (mode) {
    case M_OFF:
      fillAll(CRGB::Black);
      break;
    case M_GREEN:
      if (t < GREEN_SHOW_MS) {
        fillAll(CRGB::Green);
      } else {
        fillAll(CRGB::Black);
      }
      break;
    case M_YELLOW:
      if (blinkOn) {
        fillAll(COL_YELLOW);
      } else {
        fillAll(CRGB::Black);
      }
      break;
    case M_BLUE:
      if (blinkOn) {
        fillAll(CRGB::Blue);
      } else {
        fillAll(CRGB::Black);
      }
      break;
    case M_BLUE_SOLID:
      fillAll(CRGB::Blue);
      break;
    case M_RED:
      fillAll(CRGB::Red);
      break;
    case M_SC:
      if (blinkOn) {
        drawBitmap(SC_BITMAP, COL_YELLOW);
      } else {
        fillAll(CRGB::Black);
      }
      break;
    case M_CHEQ:
      drawChequered(blinkOn);
      break;
  }
  FastLED.show();
}

void startupFlash() {
  CRGB colors[] = { CRGB::Red, CRGB::Green, CRGB::Blue };
  for (CRGB c : colors) {
    fillAll(c);
    FastLED.show();
    delay(150);
  }
  fillAll(CRGB::Black);
  FastLED.show();
}

void setup() {
  Serial.begin(115200);
  FastLED.addLeds<WS2812B, DATA_PIN, GRB>(leds, NUM_LEDS);
  FastLED.setBrightness(BRIGHTNESS);
  FastLED.setMaxPowerInVoltsAndMilliamps(5, MAX_MA);
  startupFlash();
}

void loop() {
  readSerial();

  if (mode != M_OFF && millis() - lastCommand > TIMEOUT_MS) {
    setMode(M_OFF);
  }

  static unsigned long lastRender = 0;
  if (millis() - lastRender >= 20) {
    lastRender = millis();
    render();
  }
}