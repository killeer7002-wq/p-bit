#include <Arduino.h>

constexpr int CHANNELS = 2;
constexpr int DAC_PINS[CHANNELS] = {25, 26};
constexpr int ADC_PINS[CHANNELS] = {34, 35};

int dacValues[CHANNELS] = {131, 131};
unsigned long lastPrintMs = 0;

void setDac(int ch, int value) {
  dacValues[ch] = constrain(value, 0, 255);
  dacWrite(DAC_PINS[ch], dacValues[ch]);
}

void setup() {
  Serial.begin(115200);
  pinMode(34, INPUT);
  pinMode(35, INPUT);
}

void loop() {
  for (int v = 100; v <= 160; v += 2) {
    dacWrite(25, v);
    dacWrite(26, v);
    delay(20);
    int n1 = 0, n2 = 0;
    for (int k = 0; k < 1000; k++) {
      n1 += digitalRead(34);
      n2 += digitalRead(35);
      delayMicroseconds(50);
    }
    Serial.printf("DAC=%3d  P1=%.3f  P2=%.3f\n", v, n1 / 1000.0, n2 / 1000.0);
  }
  Serial.println("----");
  delay(3000);
}