// Стенд для двух несвязанных p-битов.
//  GPIO25 -> вход бита A (ЦАП), GPIO26 -> вход бита B (ЦАП)
//  GPIO34 <- выход бита A,       GPIO35 <- выход бита B
// Команды (строка + \n), ответы начинаются с ключевого слова:
//  set <a> <b>                 коды ЦАП 0..255
//  filt <ns>                   фильтр «глитчей» PCNT, 0 = выкл (макс ~12700 нс)
//  meas <N> <dt_ns>            N отсчётов обоих битов одним чтением регистра с шагом dt
//                              (по счётчику тактов), + число фронтов по PCNT за то же окно
//  cap <N> <dt_ns>             сырая запись N отсчётов, 2 бита на отсчёт, выгрузка hex
//  pc <ms>                     только PCNT: фронты за ms миллисекунд
//  vd 1 <n>                    напряжение на выводах ЦАП через АЦП (среднее n отсчётов)
//  ver                         версия прошивки: VER bench 2
//  ping
#include <Arduino.h>
#include "PbitHw.h"
#include "driver/pulse_cnt.h"
#include "soc/gpio_reg.h"
#include "esp_cpu.h"
#include "esp_heap_caps.h"

#define FW_VERSION "bench 2"
static const int PIN_DAC_A = pbit::PIN_DAC_A, PIN_DAC_B = pbit::PIN_DAC_B;
static const int PIN_A = pbit::PIN_OUT_A, PIN_B = pbit::PIN_OUT_B;   // в регистре GPIO_IN1: биты 2 и 3
static const uint32_t MASK_A = 1u << (PIN_A - 32), MASK_B = 1u << (PIN_B - 32);

static pcnt_unit_handle_t unitA = nullptr, unitB = nullptr;
static pcnt_channel_handle_t chA = nullptr, chB = nullptr;
static uint32_t glitchNs = 0;
static int dacA = 128, dacB = 128;

static size_t CAP_MAX = 0;                          // отсчётов (2 бита), по крупнейшему свободному блоку
static uint8_t *capBuf = nullptr;

static void makeUnit(int pin, pcnt_unit_handle_t &u, pcnt_channel_handle_t &c) {
  if (u) {
    pcnt_unit_stop(u); pcnt_unit_disable(u);
    pcnt_del_channel(c); pcnt_del_unit(u); u = nullptr; c = nullptr;
  }
  pcnt_unit_config_t uc = {};
  uc.low_limit = -32768; uc.high_limit = 32767; uc.flags.accum_count = 1;
  ESP_ERROR_CHECK(pcnt_new_unit(&uc, &u));
  if (glitchNs) {
    pcnt_glitch_filter_config_t fc = {.max_glitch_ns = glitchNs};
    ESP_ERROR_CHECK(pcnt_unit_set_glitch_filter(u, &fc));
  }
  pcnt_chan_config_t cc = {};
  cc.edge_gpio_num = pin; cc.level_gpio_num = -1;
  ESP_ERROR_CHECK(pcnt_new_channel(u, &cc, &c));
  // каждый фронт и спад +1
  ESP_ERROR_CHECK(pcnt_channel_set_edge_action(c, PCNT_CHANNEL_EDGE_ACTION_INCREASE, PCNT_CHANNEL_EDGE_ACTION_INCREASE));
  ESP_ERROR_CHECK(pcnt_unit_add_watch_point(u, 32767));
  ESP_ERROR_CHECK(pcnt_unit_enable(u));
  ESP_ERROR_CHECK(pcnt_unit_clear_count(u));
  ESP_ERROR_CHECK(pcnt_unit_start(u));
}

static void setupPcnt() { makeUnit(PIN_A, unitA, chA); makeUnit(PIN_B, unitB, chB); }

static inline int cnt(pcnt_unit_handle_t u) { int v = 0; pcnt_unit_get_count(u, &v); return v; }

static void cmdMeas(uint32_t N, uint32_t dtNs) {
  const uint32_t dtc = (uint64_t)dtNs * 240 / 1000;
  uint32_t n1 = 0, n2 = 0, n11 = 0, f1 = 0, f2 = 0, late = 0;
  int a0 = cnt(unitA), b0 = cnt(unitB);
  uint32_t prev = REG_READ(GPIO_IN1_REG);
  uint32_t t = esp_cpu_get_cycle_count();
  const uint32_t tStart = t;
  for (uint32_t i = 0; i < N; i++) {
    if (dtc) {
      t += dtc;
      int32_t d;
      while ((d = (int32_t)(t - esp_cpu_get_cycle_count())) > 0) {}
      if (d < -(int32_t)(dtc / 2)) late++;
    }
    const uint32_t v = REG_READ(GPIO_IN1_REG);
    const uint32_t a = (v & MASK_A) != 0, b = (v & MASK_B) != 0;
    n1 += a; n2 += b; n11 += a & b;
    const uint32_t x = v ^ prev;
    f1 += (x & MASK_A) != 0; f2 += (x & MASK_B) != 0;
    prev = v;
  }
  const uint32_t cyc = esp_cpu_get_cycle_count() - tStart;
  int a1 = cnt(unitA), b1 = cnt(unitB);
  Serial.printf("MEAS a=%d b=%d N=%u dt_ns=%u n1=%u n2=%u n11=%u f1=%u f2=%u e1=%d e2=%d cyc=%u late=%u glitch=%u\n",
                dacA, dacB, N, dtNs, n1, n2, n11, f1, f2, a1 - a0, b1 - b0, cyc, late, glitchNs);
}

static void cmdCap(uint32_t N, uint32_t dtNs) {
  if (N > CAP_MAX) N = CAP_MAX;
  if (!capBuf || N == 0) { Serial.println("ERR nobuf"); return; }
  memset(capBuf, 0, (N + 3) / 4);
  const uint32_t dtc = (uint64_t)dtNs * 240 / 1000;
  uint32_t late = 0;
  int a0 = cnt(unitA), b0 = cnt(unitB);
  uint32_t t = esp_cpu_get_cycle_count();
  const uint32_t tStart = t;
  for (uint32_t i = 0; i < N; i++) {
    if (dtc) {
      t += dtc;
      int32_t d;
      while ((d = (int32_t)(t - esp_cpu_get_cycle_count())) > 0) {}
      if (d < -(int32_t)(dtc / 2)) late++;
    }
    const uint32_t v = REG_READ(GPIO_IN1_REG);
    const uint8_t s = ((v & MASK_A) ? 1 : 0) | ((v & MASK_B) ? 2 : 0);
    capBuf[i >> 2] |= s << ((i & 3) * 2);
  }
  const uint32_t cyc = esp_cpu_get_cycle_count() - tStart;
  int a1 = cnt(unitA), b1 = cnt(unitB);
  Serial.printf("CAP a=%d b=%d N=%u dt_ns=%u cyc=%u late=%u e1=%d e2=%d glitch=%u\n",
                dacA, dacB, N, dtNs, cyc, late, a1 - a0, b1 - b0, glitchNs);
  const size_t nb = (N + 3) / 4;
  static const char hx[] = "0123456789abcdef";
  char line[129];
  for (size_t i = 0; i < nb; i += 64) {
    size_t k = 0;
    for (size_t j = i; j < nb && j < i + 64; j++) { line[k++] = hx[capBuf[j] >> 4]; line[k++] = hx[capBuf[j] & 15]; }
    line[k] = 0;
    Serial.print(line); Serial.print('\n');
  }
  Serial.println("END");
}

void setup() {
  Serial.setRxBufferSize(1024);
  Serial.begin(921600);
  pinMode(PIN_A, INPUT); pinMode(PIN_B, INPUT);
  analogSetAttenuation(ADC_11db);
  dacWrite(PIN_DAC_A, dacA); dacWrite(PIN_DAC_B, dacB);
  size_t blk = heap_caps_get_largest_free_block(MALLOC_CAP_8BIT);
  size_t bytes = blk > 8192 ? blk - 4096 : 1024;
  capBuf = (uint8_t *)malloc(bytes);
  CAP_MAX = capBuf ? bytes * 4 : 0;
  setupPcnt();
  delay(100);
  Serial.printf("READY pbit-" FW_VERSION " capmax=%u\n", (unsigned)CAP_MAX);
}

void loop() {
  static char buf[96]; static size_t len = 0;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c != '\n') { if (len < sizeof(buf) - 1) buf[len++] = c; continue; }
    buf[len] = 0; len = 0;
    unsigned long p1 = 0, p2 = 0;
    if (sscanf(buf, "set %lu %lu", &p1, &p2) == 2) {
      dacA = constrain((int)p1, 0, 255); dacB = constrain((int)p2, 0, 255);
      dacWrite(PIN_DAC_A, dacA); dacWrite(PIN_DAC_B, dacB);
      Serial.printf("OK set %d %d\n", dacA, dacB);
    } else if (sscanf(buf, "filt %lu", &p1) == 1) {
      glitchNs = p1; setupPcnt(); Serial.printf("OK filt %u\n", glitchNs);
    } else if (sscanf(buf, "meas %lu %lu", &p1, &p2) == 2) {
      cmdMeas(p1, p2);
    } else if (sscanf(buf, "cap %lu %lu", &p1, &p2) == 2) {
      cmdCap(p1, p2);
    } else if (sscanf(buf, "pc %lu", &p1) == 1) {
      int a0 = cnt(unitA), b0 = cnt(unitB);
      delay(p1);
      Serial.printf("PC ms=%lu e1=%d e2=%d glitch=%u\n", p1, cnt(unitA) - a0, cnt(unitB) - b0, glitchNs);
    } else if (sscanf(buf, "vd %lu %lu", &p1, &p2) == 2) {
      // напряжение на выводах ЦАП через АЦП2 того же вывода (GPIO25 = ADC2_CH8, GPIO26 = ADC2_CH9)
      uint32_t sa = 0, sb = 0;
      for (uint32_t i = 0; i < p2; i++) { sa += analogReadMilliVolts(PIN_DAC_A); sb += analogReadMilliVolts(PIN_DAC_B); }
      dacWrite(PIN_DAC_A, dacA); dacWrite(PIN_DAC_B, dacB);
      Serial.printf("VD a=%d b=%d mvA_x100=%lu mvB_x100=%lu n=%lu\n", dacA, dacB,
                    (unsigned long)(100ull * sa / p2), (unsigned long)(100ull * sb / p2), p2);
    } else if (strcmp(buf, "ver") == 0) {
      Serial.println("VER " FW_VERSION);
    } else if (strcmp(buf, "ping") == 0) {
      Serial.println("PONG");
    } else if (buf[0]) {
      Serial.printf("ERR %s\n", buf);
    }
  }
}
