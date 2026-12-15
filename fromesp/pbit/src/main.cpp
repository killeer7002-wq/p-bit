#include <Arduino.h>

constexpr int DAC_PIN = 25;
constexpr int ADC_PIN = 34;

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