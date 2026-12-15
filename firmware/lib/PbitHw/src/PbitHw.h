// Общая распиновка стенда p-битов. Подключается во все прошивки: #include "PbitHw.h"
// При перепайке менять только здесь.
//
//   канал A: GPIO25 (ЦАП) -> вход бита,  выход бита -> GPIO34
//   канал B: GPIO26 (ЦАП) -> вход бита,  выход бита -> GPIO35
//   GPIO34/35 — только входы, без подтяжки; ЦАП у ESP32 есть только на GPIO25/26.
#pragma once
#include <Arduino.h>

namespace pbit {
constexpr int PIN_DAC_A = 25, PIN_DAC_B = 26;   // ЦАП -> вход бита
constexpr int PIN_OUT_A = 34, PIN_OUT_B = 35;   // выход бита -> ESP32
constexpr int DAC_PINS[2] = {PIN_DAC_A, PIN_DAC_B};
constexpr int OUT_PINS[2] = {PIN_OUT_A, PIN_OUT_B};
}  // namespace pbit
