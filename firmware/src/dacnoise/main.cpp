// Шум и установление ЦАП ESP32, измеренные встроенным АЦП. Обработка: scripts/dac_noise.py
//
// ЦАП и АЦП берутся напрямую через ESP-IDF (dac_oneshot, adc_oneshot), без dacWrite/analogRead:
// analogRead в Arduino отключает ЦАП на том же выводе, а IDF разрешает читать вывод ЦАП через АЦП2,
// пока ЦАП его держит (так сделан официальный пример IDF dac_oneshot).
//
// Команды (строка + \n), ответы начинаются с ключевого слова:
//  set <a> <b>                       коды ЦАП A (GPIO25) и B (GPIO26), 0..255
//  att <0|2|6|12>                    ослабление АЦП, дБ (12 = до ~3.1 В, 6 = до ~1.75 В); по умолчанию 12
//  cal                               таблица сырой код АЦП -> мВ (заводская калибровка line fitting) для обоих АЦП
//  adc <N> <dt_us> <gpio>...         N кадров с шагом dt_us; в кадре по очереди читаются 1..4 вывода.
//                                    Ответ: ADC …, затем сырые коды hex по 4 символа, затем END
//  avg <n> <gpio>...                 n кадров подряд, ответ AVG: суммы и суммы квадратов сырых кодов
//  step <ch> <c0> <c1> <tmax_ns> <dstep_ns> <reps> <gpio>
//                                    ступенька ЦАП ch (0=A, 1=B) c0 -> c1, АЦП на <gpio> через задержку d после записи,
//                                    d = 0, dstep, … tmax; на каждую d reps повторов. Ответ: строки S, затем END
//  ver                               VER dacnoise 1
//  ping                              PONG
#include <Arduino.h>
#include "PbitHw.h"
#include "driver/dac_oneshot.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"
#include "esp_cpu.h"
#include "esp_heap_caps.h"
#include "esp_idf_version.h"

#define FW_VERSION "dacnoise 1"

#if ESP_IDF_VERSION >= ESP_IDF_VERSION_VAL(5, 2, 0)
static const adc_atten_t ATT_MAX = ADC_ATTEN_DB_12;
#else
static const adc_atten_t ATT_MAX = ADC_ATTEN_DB_11;
#endif

static dac_oneshot_handle_t dacH[2] = {nullptr, nullptr};
static adc_oneshot_unit_handle_t adcU[2] = {nullptr, nullptr};      // [0] = ADC1, [1] = ADC2
static adc_cali_handle_t cali[2] = {nullptr, nullptr};
static adc_atten_t atten = ATT_MAX;
static int attDb = 12;
static int dacCode[2] = {128, 128};

static uint16_t *buf = nullptr;
static size_t BUF_MAX = 0;                                          // отсчётов uint16

struct Ch { adc_unit_t unit; adc_channel_t chan; int gpio; };

static inline uint32_t cyc() { return esp_cpu_get_cycle_count(); }

static void setDac(int ch, int code) {
  dacCode[ch] = constrain(code, 0, 255);
  dac_oneshot_output_voltage(dacH[ch], (uint8_t)dacCode[ch]);
}

static void makeCali() {
  for (int u = 0; u < 2; u++) {
    if (cali[u]) { adc_cali_delete_scheme_line_fitting(cali[u]); cali[u] = nullptr; }
    adc_cali_line_fitting_config_t cc = {};
    cc.unit_id = u == 0 ? ADC_UNIT_1 : ADC_UNIT_2;
    cc.atten = atten;
    cc.bitwidth = ADC_BITWIDTH_12;
    cc.default_vref = 1100;                                          // если в eFuse нет калибровки
    if (adc_cali_create_scheme_line_fitting(&cc, &cali[u]) != ESP_OK) cali[u] = nullptr;
  }
}

// вывод -> (АЦП, канал), с настройкой канала под текущее ослабление
static bool getCh(int gpio, Ch &c) {
  adc_unit_t u; adc_channel_t ch;
  if (adc_oneshot_io_to_channel(gpio, &u, &ch) != ESP_OK) return false;
  adc_oneshot_chan_cfg_t cfg = {};
  cfg.atten = atten; cfg.bitwidth = ADC_BITWIDTH_12;
  if (adc_oneshot_config_channel(adcU[u == ADC_UNIT_1 ? 0 : 1], ch, &cfg) != ESP_OK) return false;
  c.unit = u; c.chan = ch; c.gpio = gpio;
  return true;
}

static inline int rd(const Ch &c) {
  int raw = 0;
  adc_oneshot_read(adcU[c.unit == ADC_UNIT_1 ? 0 : 1], c.chan, &raw);
  return raw;
}

// разбор списка выводов после первых nskip чисел; возвращает число каналов или -1
static int parseCh(const char *s, int nskip, Ch *chs, int maxCh) {
  char tmp[96]; strncpy(tmp, s, sizeof(tmp) - 1); tmp[sizeof(tmp) - 1] = 0;
  char *save = nullptr; char *tok = strtok_r(tmp, " ", &save);    // имя команды
  for (int i = 0; i < nskip && tok; i++) tok = strtok_r(nullptr, " ", &save);
  int k = 0;
  while ((tok = strtok_r(nullptr, " ", &save)) && k < maxCh) {
    if (!getCh(atoi(tok), chs[k])) { Serial.printf("ERR pin %s не АЦП\n", tok); return -1; }
    k++;
  }
  if (k == 0) { Serial.println("ERR нет выводов"); return -1; }
  return k;
}

static void cmdAdc(const char *line) {
  unsigned long N = 0, dtUs = 0;
  if (sscanf(line, "adc %lu %lu", &N, &dtUs) != 2) { Serial.println("ERR adc"); return; }
  Ch chs[4]; int k = parseCh(line, 2, chs, 4);
  if (k < 0) return;
  if (N * k > BUF_MAX) N = BUF_MAX / k;
  const uint32_t dtc = dtUs * 240;
  uint32_t late = 0, lagCyc = 0;
  for (int j = 0; j < k; j++) rd(chs[j]);                          // прогрев
  uint32_t t = cyc();
  const uint32_t t0 = t;
  for (uint32_t i = 0; i < N; i++) {
    if (dtc) {
      t += dtc;
      int32_t d;
      while ((d = (int32_t)(t - cyc())) > 0) {}
      if (d < -(int32_t)(dtc / 2)) late++;
    }
    const uint32_t f0 = cyc();
    for (int j = 0; j < k; j++) buf[i * k + j] = (uint16_t)rd(chs[j]);
    if (i == 0) lagCyc = cyc() - f0;
  }
  const uint32_t total = cyc() - t0;
  Serial.printf("ADC N=%lu dt_us=%lu k=%d cyc=%u late=%u frame_cyc=%u att=%d dacA=%d dacB=%d pins=",
                N, dtUs, k, total, late, lagCyc, attDb, dacCode[0], dacCode[1]);
  for (int j = 0; j < k; j++) Serial.printf(j ? ",%d" : "%d", chs[j].gpio);
  Serial.print('\n');
  static const char hx[] = "0123456789abcdef";
  char out[257];
  const size_t tot = N * k;
  for (size_t i = 0; i < tot; i += 64) {
    size_t m = 0;
    for (size_t j = i; j < tot && j < i + 64; j++) {
      uint16_t v = buf[j];
      out[m++] = hx[(v >> 12) & 15]; out[m++] = hx[(v >> 8) & 15]; out[m++] = hx[(v >> 4) & 15]; out[m++] = hx[v & 15];
    }
    out[m] = 0;
    Serial.print(out); Serial.print('\n');
  }
  Serial.println("END");
}

static void cmdAvg(const char *line) {
  unsigned long n = 0;
  if (sscanf(line, "avg %lu", &n) != 1 || n == 0) { Serial.println("ERR avg"); return; }
  Ch chs[4]; int k = parseCh(line, 1, chs, 4);
  if (k < 0) return;
  uint64_t s[4] = {0}, s2[4] = {0};
  const uint32_t t0 = cyc();
  for (uint32_t i = 0; i < n; i++)
    for (int j = 0; j < k; j++) { uint32_t v = rd(chs[j]); s[j] += v; s2[j] += (uint64_t)v * v; }
  const uint32_t total = cyc() - t0;
  Serial.printf("AVG n=%lu k=%d cyc=%u att=%d", n, k, total, attDb);
  for (int j = 0; j < k; j++)
    Serial.printf(" p%d=%d s%d=%llu q%d=%llu", j, chs[j].gpio, j, (unsigned long long)s[j], j, (unsigned long long)s2[j]);
  Serial.print('\n');
}

static void cmdStep(const char *line) {
  unsigned long ch, c0, c1, tmax, dstep, reps, gpio;
  if (sscanf(line, "step %lu %lu %lu %lu %lu %lu %lu", &ch, &c0, &c1, &tmax, &dstep, &reps, &gpio) != 7 || ch > 1 ||
      dstep == 0 || reps == 0) { Serial.println("ERR step"); return; }
  Ch c;
  if (!getCh((int)gpio, c)) { Serial.println("ERR pin"); return; }
  const int keep = dacCode[ch];
  // длительность самого чтения АЦП: повтор, в который попало прерывание (он дольше), отбрасывается
  uint32_t base = UINT32_MAX;
  for (int i = 0; i < 32; i++) { uint32_t a = cyc(); rd(c); uint32_t b = cyc() - a; if (b < base) base = b; }
  const uint32_t slack = 240 * 2;                                  // 2 мкс запаса
  Serial.printf("STEP ch=%lu c0=%lu c1=%lu tmax_ns=%lu dstep_ns=%lu reps=%lu pin=%lu att=%d read_ns=%u\n",
                ch, c0, c1, tmax, dstep, reps, gpio, attDb, (unsigned)(base * 1000 / 240));
  for (unsigned long d = 0; d <= tmax; d += dstep) {
    const uint32_t dc = (uint64_t)d * 240 / 1000;
    uint64_t s = 0, s2 = 0;
    unsigned long got = 0, tries = 0;
    while (got < reps && tries < reps * 4) {
      tries++;
      setDac(ch, c0);
      delayMicroseconds(300);                                      // c0 установилось
      const uint32_t t0 = cyc();
      dac_oneshot_output_voltage(dacH[ch], (uint8_t)c1);
      while ((uint32_t)(cyc() - t0) < dc) {}
      const uint32_t v = rd(c);
      if ((uint32_t)(cyc() - t0) > dc + base + slack) continue;   // прервали — повторить
      s += v; s2 += (uint64_t)v * v; got++;
    }
    Serial.printf("S d_ns=%lu s=%llu q=%llu n=%lu\n", d, (unsigned long long)s, (unsigned long long)s2, got);
  }
  setDac(ch, keep);
  Serial.println("END");
}

static void cmdCal() {
  for (int u = 0; u < 2; u++) {
    Serial.printf("CAL unit=%d att=%d ok=%d tab=", u + 1, attDb, cali[u] ? 1 : 0);
    for (int r = 0; r <= 4096; r += 128) {
      int raw = r > 4095 ? 4095 : r, mv = -1;
      if (cali[u]) adc_cali_raw_to_voltage(cali[u], raw, &mv);
      Serial.printf(r ? ",%d:%d" : "%d:%d", raw, mv);
    }
    Serial.print('\n');
  }
}

void setup() {
  Serial.setRxBufferSize(1024);
  Serial.begin(921600);
  for (int i = 0; i < 2; i++) {
    dac_oneshot_config_t dc = {};
    dc.chan_id = i == 0 ? DAC_CHAN_0 : DAC_CHAN_1;                  // GPIO25, GPIO26
    ESP_ERROR_CHECK(dac_oneshot_new_channel(&dc, &dacH[i]));
    setDac(i, dacCode[i]);
  }
  adc_oneshot_unit_init_cfg_t u1 = {}; u1.unit_id = ADC_UNIT_1;
  adc_oneshot_unit_init_cfg_t u2 = {}; u2.unit_id = ADC_UNIT_2;
  ESP_ERROR_CHECK(adc_oneshot_new_unit(&u1, &adcU[0]));
  ESP_ERROR_CHECK(adc_oneshot_new_unit(&u2, &adcU[1]));
  makeCali();
  size_t blk = heap_caps_get_largest_free_block(MALLOC_CAP_8BIT);
  size_t bytes = blk > 16384 ? blk - 8192 : 4096;
  buf = (uint16_t *)malloc(bytes);
  BUF_MAX = buf ? bytes / 2 : 0;
  delay(100);
  Serial.printf("READY pbit-" FW_VERSION " bufmax=%u\n", (unsigned)BUF_MAX);
}

void loop() {
  static char line[96]; static size_t len = 0;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c != '\n') { if (len < sizeof(line) - 1) line[len++] = c; continue; }
    line[len] = 0; len = 0;
    unsigned long p1 = 0, p2 = 0;
    if (sscanf(line, "set %lu %lu", &p1, &p2) == 2) {
      setDac(0, (int)p1); setDac(1, (int)p2);
      Serial.printf("OK set %d %d\n", dacCode[0], dacCode[1]);
    } else if (sscanf(line, "att %lu", &p1) == 1) {
      switch (p1) {
        case 0: atten = ADC_ATTEN_DB_0; break;
        case 2: atten = ADC_ATTEN_DB_2_5; break;
        case 6: atten = ADC_ATTEN_DB_6; break;
        default: atten = ATT_MAX; p1 = 12;
      }
      attDb = (int)p1; makeCali();
      Serial.printf("OK att %d\n", attDb);
    } else if (strncmp(line, "adc ", 4) == 0) {
      cmdAdc(line);
    } else if (strncmp(line, "avg ", 4) == 0) {
      cmdAvg(line);
    } else if (strncmp(line, "step ", 5) == 0) {
      cmdStep(line);
    } else if (strcmp(line, "cal") == 0) {
      cmdCal();
    } else if (strcmp(line, "ver") == 0) {
      Serial.println("VER " FW_VERSION);
    } else if (strcmp(line, "ping") == 0) {
      Serial.println("PONG");
    } else if (line[0]) {
      Serial.printf("ERR %s\n", line);
    }
  }
}
