#include <Arduino.h>
#include "PbitHw.h"

// Один бит: ЦАП GPIO25 меняется клавишами + / -, раз в 0.3 с печатается напряжение на GPIO34.

constexpr int DAC_PIN = pbit::PIN_DAC_A;
constexpr int ADC_PIN = pbit::PIN_OUT_A;

int dacValue = 131;
unsigned long lastPrintMs = 0;

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
  analogSetPinAttenuation(ADC_PIN, ADC_11db);
  dacWrite(DAC_PIN, dacValue);

  Serial.println("+ / - : change DAC by one step");
}

void loop() {
  while (Serial.available() > 0) {
    const char command = Serial.read();

    if (command == '+' && dacValue < 255) {
      dacWrite(DAC_PIN, ++dacValue);
    } else if (command == '-' && dacValue > 0) {
      dacWrite(DAC_PIN, --dacValue);
    }
  }

  const unsigned long now = millis();
  if (now - lastPrintMs >= 300) {
    lastPrintMs = now;
    const unsigned int outputMv = analogReadMilliVolts(ADC_PIN);
    Serial.printf("DAC=%d  GPIO34=%u mV\n", dacValue, outputMv);
  }
}