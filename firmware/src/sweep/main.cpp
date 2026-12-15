#include <Arduino.h>
#include "PbitHw.h"

// Ранний скетч: развёртка обоих ЦАП 100…160, доли единиц P1/P2 в монитор (115200 бод).

constexpr int CHANNELS = 2;
constexpr int DAC_PINS[CHANNELS] = {pbit::PIN_DAC_A, pbit::PIN_DAC_B};
constexpr int ADC_PINS[CHANNELS] = {pbit::PIN_OUT_A, pbit::PIN_OUT_B};

int dacValues[CHANNELS] = {131, 131};
unsigned long lastPrintMs = 0;

void setDac(int ch, int value) {
  dacValues[ch] = constrain(value, 0, 255);
  dacWrite(DAC_PINS[ch], dacValues[ch]);
}

void setup() {
  Serial.begin(115200);
  pinMode(pbit::PIN_OUT_A, INPUT);
  pinMode(pbit::PIN_OUT_B, INPUT);
}

void loop() {
  for (int v = 100; v <= 160; v += 2) {
    dacWrite(pbit::PIN_DAC_A, v);
    dacWrite(pbit::PIN_DAC_B, v);
    delay(20);
    int n1 = 0, n2 = 0;
    for (int k = 0; k < 1000; k++) {
      n1 += digitalRead(pbit::PIN_OUT_A);
      n2 += digitalRead(pbit::PIN_OUT_B);
      delayMicroseconds(50);
    }
    Serial.printf("DAC=%3d  P1=%.3f  P2=%.3f\n", v, n1 / 1000.0, n2 / 1000.0);
  }
  Serial.println("----");
  delay(3000);
}