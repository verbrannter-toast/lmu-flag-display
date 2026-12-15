// Flag matrix test for ESP32-C3 Supermini + 8x8 WS2812 panel (CJMCU-64)
// Library: FastLED (Arduino IDE -> Library Manager -> "FastLED" by Daniel Garcia)
//
// Runs in a loop:
//   1. Pixel walk  - fills the LEDs in data order, so you can see where pixel 0 is
//   2. Colour test - red, green, blue (checks the colour order)
//   3. Flag demo   - yellow, blue, red, green, safety car, chequered

#include <FastLED.h>

// ---------- Settings ----------
#define DATA_PIN    4       // GPIO the DIN wire (via 330R) is connected to
#define WIDTH       8
#define HEIGHT      8
#define NUM_LEDS    (WIDTH * HEIGHT)
#define BRIGHTNESS  1      // 0-255. Keep it low while testing.
#define MAX_MA      400     // current limit in mA, safe for USB power

#define SERPENTINE  false   // true if every second row runs backwards
#define FLIP_X      false   // true if text appears mirrored left/right
#define FLIP_Y      false   // true if text appears upside down
// -------------------------------

CRGB leds[NUM_LEDS];

// Convert x/y (0,0 = top left) to the LED index on the panel
uint16_t XY(uint8_t x, uint8_t y) {
  if (FLIP_X) x = WIDTH - 1 - x;
  if (FLIP_Y) y = HEIGHT - 1 - y;
  if (SERPENTINE && (y & 1)) x = WIDTH - 1 - x;
  return y * WIDTH + x;
}

void showSolid(CRGB color) {
  fill_solid(leds, NUM_LEDS, color);
  FastLED.show();
}

void clearAll() {
  showSolid(CRGB::Black);
}

// Draws an 8x8 bitmap: '#' = lit, anything else = off
void drawBitmap(const char* rows[HEIGHT], CRGB fg, CRGB bg = CRGB::Black) {
  for (uint8_t y = 0; y < HEIGHT; y++) {
    for (uint8_t x = 0; x < WIDTH; x++) {
      leds[XY(x, y)] = (rows[y][x] == '#') ? fg : bg;
    }
  }
  FastLED.show();
}

const char* SC_BITMAP[HEIGHT] = {
  "........",
  "###..###",
  "#....#..",
  "###..#..",
  "..#..#..",
  "###..###",
  "........",
  "........"
};

// ---------- Tests ----------

void pixelWalk() {
  Serial.println("Pixel walk: first LED is green, then it fills in data order");
  clearAll();
  for (int i = 0; i < NUM_LEDS; i++) {
    if (i == 0) {
      leds[i] = CRGB::Green;
    } else {
      leds[i] = CHSV(i * 4, 255, 255);
    }
    FastLED.show();
    delay(40);
  }
  delay(1000);
}

void colourTest() {
  Serial.println("Colour test: RED");
  showSolid(CRGB::Red);
  delay(1000);
  Serial.println("Colour test: GREEN");
  showSolid(CRGB::Green);
  delay(1000);
  Serial.println("Colour test: BLUE");
  showSolid(CRGB::Blue);
  delay(1000);
}

void blinkSolid(CRGB color, int times, int onMs = 400, int offMs = 250) {
  for (int i = 0; i < times; i++) {
    showSolid(color);
    delay(onMs);
    clearAll();
    delay(offMs);
  }
}

void chequered() {
  for (uint8_t y = 0; y < HEIGHT; y++) {
    for (uint8_t x = 0; x < WIDTH; x++) {
      bool white = (x + y) % 2 == 0;
      leds[XY(x, y)] = white ? CRGB::White : CRGB::Black;
    }
  }
  FastLED.show();
}

void flagDemo() {
  Serial.println("Flag: YELLOW");
  blinkSolid(CRGB(255, 180, 0), 4);

  Serial.println("Flag: BLUE");
  blinkSolid(CRGB::Blue, 4);

  Serial.println("Flag: RED");
  showSolid(CRGB::Red);
  delay(2000);

  Serial.println("Flag: GREEN");
  showSolid(CRGB::Green);
  delay(2000);

  Serial.println("Safety car: SC");
  for (int i = 0; i < 4; i++) {
    drawBitmap(SC_BITMAP, CRGB(255, 180, 0));
    delay(500);
    clearAll();
    delay(300);
  }

  Serial.println("Flag: CHEQUERED");
  chequered();
  delay(2000);

  clearAll();
  delay(1000);
}

// ---------- Main ----------

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("Flag matrix test starting");

  FastLED.addLeds<WS2812B, DATA_PIN, GRB>(leds, NUM_LEDS);
  FastLED.setBrightness(BRIGHTNESS);
  FastLED.setMaxPowerInVoltsAndMilliamps(5, MAX_MA);
  clearAll();
}

void loop() {
  pixelWalk();
  colourTest();
  flagDemo();
}