// Sim racing flag display - ESP32-C3 Supermini + 8x8 WS2812 panel
// Library: FastLED
//
// Listens on USB serial (115200) for one command per line:
//   OFF, GREEN, YELLOW, BLUE, BLUE_SOLID, RED, SC, CHEQ
// Two flags at once, joined with "+", split the display in two halves:
//   YELLOW+BLUE_SOLID   -> first flag on one half, second on the other
// The PC script resends the current state a few times per second.
// If nothing arrives for TIMEOUT_MS, the display turns off.
//
// You can test it by hand in the Arduino Serial Monitor:
// set the line ending to "Newline" and type e.g. YELLOW or YELLOW+BLUE.

#include <FastLED.h>

// ---------- Settings ----------
#define DATA_PIN         4
#define WIDTH            8
#define HEIGHT           8
#define NUM_LEDS         (WIDTH * HEIGHT)
#define BRIGHTNESS       60      // 0-255
#define MAX_MA           400     // current limit for USB power

#define SERPENTINE       false
#define FLIP_X           false   // set to match your mounting (see test sketch)
#define FLIP_Y           false

#define SPLIT_TOP_BOTTOM false   // false: left | right halves, true: top / bottom

#define BLINK_MS         400     // blink speed for waved flags
#define GREEN_SHOW_MS    3000    // green is shown briefly, then the panel goes dark
#define TIMEOUT_MS       5000    // no command for this long -> OFF
// -------------------------------

CRGB leds[NUM_LEDS];

const CRGB COL_YELLOW = CRGB(255, 180, 0);

enum Mode { M_NONE, M_OFF, M_GREEN, M_YELLOW, M_BLUE, M_BLUE_SOLID, M_RED, M_SC, M_CHEQ };

Mode modeA = M_OFF;   // whole display, or first half when split
Mode modeB = M_NONE;  // second half, M_NONE = not split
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

// ---------- Commands ----------

bool parseMode(const String& cmd, Mode& out) {
  if (cmd == "OFF")        { out = M_OFF;        return true; }
  if (cmd == "GREEN")      { out = M_GREEN;      return true; }
  if (cmd == "YELLOW")     { out = M_YELLOW;     return true; }
  if (cmd == "BLUE")       { out = M_BLUE;       return true; }
  if (cmd == "BLUE_SOLID") { out = M_BLUE_SOLID; return true; }
  if (cmd == "RED")        { out = M_RED;        return true; }
  if (cmd == "SC")         { out = M_SC;         return true; }
  if (cmd == "CHEQ")       { out = M_CHEQ;       return true; }
  return false;
}

// Patterns (SC text, chequered) need the whole panel
bool isPattern(Mode m) {
  return m == M_SC || m == M_CHEQ;
}

void setModes(Mode a, Mode b) {
  // Only restart the timer on a real change, so green shows once per change
  if (a != modeA || b != modeB) {
    modeA = a;
    modeB = b;
    modeSince = millis();
  }
}

void handleLine(String line) {
  line.trim();
  line.toUpperCase();
  if (line.length() == 0) return;

  Mode a, b = M_NONE;
  int plus = line.indexOf('+');
  if (plus < 0) {
    if (!parseMode(line, a)) return;
  } else {
    if (!parseMode(line.substring(0, plus), a)) return;
    if (!parseMode(line.substring(plus + 1), b)) return;
    if (isPattern(a) || isPattern(b)) return;  // can't split those
  }
  setModes(a, b);
  lastCommand = millis();
}

void readSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      handleLine(lineBuf);
      lineBuf = "";
    } else if (lineBuf.length() < 32) {
      lineBuf += c;
    }
  }
}

// ---------- Drawing ----------

// Colour of a plain flag at time t (ms since it started)
CRGB flagColor(Mode m, unsigned long t) {
  bool blinkOn = (t / BLINK_MS) % 2 == 0;
  switch (m) {
    case M_GREEN:      return (t < GREEN_SHOW_MS) ? CRGB(CRGB::Green) : CRGB(CRGB::Black);
    case M_YELLOW:     return blinkOn ? COL_YELLOW : CRGB(CRGB::Black);
    case M_BLUE:       return blinkOn ? CRGB(CRGB::Blue) : CRGB(CRGB::Black);
    case M_BLUE_SOLID: return CRGB::Blue;
    case M_RED:        return CRGB::Red;
    default:           return CRGB::Black;
  }
}

// true if pixel (x, y) belongs to the second half
bool inSecondHalf(uint8_t x, uint8_t y) {
  if (SPLIT_TOP_BOTTOM) return y >= HEIGHT / 2;
  return x >= WIDTH / 2;
}

void drawSC(bool on) {
  for (uint8_t y = 0; y < HEIGHT; y++) {
    for (uint8_t x = 0; x < WIDTH; x++) {
      bool lit = on && SC_BITMAP[y][x] == '#';
      leds[XY(x, y)] = lit ? COL_YELLOW : CRGB(CRGB::Black);
    }
  }
}

void drawChequered(bool phase) {
  for (uint8_t y = 0; y < HEIGHT; y++) {
    for (uint8_t x = 0; x < WIDTH; x++) {
      bool white = (((x / 2) + (y / 2)) % 2 == 0) != phase;
      leds[XY(x, y)] = white ? CRGB(CRGB::White) : CRGB(CRGB::Black);
    }
  }
}

void render() {
  unsigned long t = millis() - modeSince;
  bool blinkOn = (t / BLINK_MS) % 2 == 0;

  if (modeA == M_SC) {
    drawSC(blinkOn);
  } else if (modeA == M_CHEQ) {
    drawChequered(blinkOn);
  } else if (modeB == M_NONE) {
    fill_solid(leds, NUM_LEDS, flagColor(modeA, t));
  } else {
    CRGB a = flagColor(modeA, t);
    CRGB b = flagColor(modeB, t);
    for (uint8_t y = 0; y < HEIGHT; y++) {
      for (uint8_t x = 0; x < WIDTH; x++) {
        leds[XY(x, y)] = inSecondHalf(x, y) ? b : a;
      }
    }
  }
  FastLED.show();
}

void startupFlash() {
  CRGB colors[] = { CRGB::Red, CRGB::Green, CRGB::Blue };
  for (CRGB c : colors) {
    fill_solid(leds, NUM_LEDS, c);
    FastLED.show();
    delay(150);
  }
  fill_solid(leds, NUM_LEDS, CRGB::Black);
  FastLED.show();
}

// ---------- Main ----------

void setup() {
  Serial.begin(115200);
  FastLED.addLeds<WS2812B, DATA_PIN, GRB>(leds, NUM_LEDS);
  FastLED.setBrightness(BRIGHTNESS);
  FastLED.setMaxPowerInVoltsAndMilliamps(5, MAX_MA);
  startupFlash();
}

void loop() {
  readSerial();

  if (modeA != M_OFF && millis() - lastCommand > TIMEOUT_MS) {
    setModes(M_OFF, M_NONE);
  }

  static unsigned long lastRender = 0;
  if (millis() - lastRender >= 20) {
    lastRender = millis();
    render();
  }
}