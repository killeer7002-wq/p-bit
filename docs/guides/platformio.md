# PlatformIO: как это устроено и как с ним работать

Короткий справочник для нашего стенда (ESP32 + p-биты). Примеры взяты из папки `firmware/` этого репозитория.

---

## 1. Что такое PlatformIO в одном абзаце

PlatformIO — это **система сборки и менеджер пакетов для микроконтроллеров**. Сам по себе он не компилятор и не
IDE. Он читает файл `platformio.ini`, по нему сам скачивает всё, что нужно (компилятор для ESP32, фреймворк Arduino,
утилиту заливки `esptool`), собирает прошивку, заливает её в плату по USB и открывает монитор порта. Всем этим
управляет одна команда `pio` в терминале. Расширение для VS Code — это просто кнопки поверх тех же команд `pio`.

Аналогия с Python: `platformio.ini` — это как `requirements.txt` + `Makefile` в одном файле, а `pio` — как `pip` +
`make`.

---

## 2. Что происходит, когда вы пишете `pio run -t upload`

```
platformio.ini ──► какие плата, фреймворк, флаги?
      │
      ▼
~/.platformio/  ──► нет нужных пакетов? скачать (один раз):
      │              platforms/espressif32        описание платформы
      │              packages/toolchain-xtensa-…  компилятор gcc для ядра ESP32 (Xtensa)
      │              packages/framework-arduinoespressif32   Arduino-ядро + ESP-IDF
      │              packages/tool-esptoolpy      заливка по USB
      ▼
компиляция: src/*.cpp + lib/*/ + фреймворк ──► .pio/build/<env>/*.o
      ▼
линковка ──► .pio/build/<env>/firmware.elf   (с отладочной информацией; .map — карта памяти)
      ▼
          ──► .pio/build/<env>/firmware.bin   (то, что реально пишется во flash)
      ▼
esptool по USB-UART (/dev/ttyUSB0) пишет во flash ESP32:
          bootloader.bin  → 0x1000
          partitions.bin  → 0x8000
          firmware.bin    → 0x10000
      ▼
ESP32 перезагружается и запускает setup(), потом loop() по кругу
```

Всё это видно у нас на диске после сборки: `firmware/.pio/build/bench/firmware.bin` (~330 КБ) — это и есть прошивка стенда.
Папку `.pio/` можно смело удалять в любой момент, она пересоберётся. В git она не нужна.

Пакеты из `~/.platformio/` общие для всех проектов на компьютере, поэтому второй проект собирается быстро.

---

## 3. Структура одного проекта

**Правило: один проект = одна папка = один `platformio.ini` в её корне.** Всё остальное ищется относительно него.

```
firmware/                    ← корень проекта (здесь запускают pio)
├── platformio.ini           ← обязательный: настройки и окружения
├── src/                     ← ваш код прошивки. Здесь ровно один setup()/loop() на окружение
│   └── main.cpp
├── include/                 ← общие заголовки .h для src/ (пины, константы)
├── lib/                     ← ваши библиотеки: каждая в своей папке
│   └── PbitHw/
│       ├── library.json
│       └── src/PbitHw.h
├── test/                    ← модульные тесты (pio test)
└── .pio/                    ← создаётся сам: результаты сборки. Не трогать, в git не класть
```

Файлы `include/README`, `lib/README`, `test/README`, которые создаёт `pio project init`, — это заготовки, которые
PlatformIO создаёт при `pio project init`. В них только пояснения, код от них не зависит.

`.vscode/` тоже создаёт PlatformIO (подсказки для автодополнения). Если открывать в VS Code не тот уровень папок,
автодополнение ломается: открывать нужно **именно папку с `platformio.ini`**.

### Как было раньше в `fromesp/` и почему переделали

```
fromesp/   (было)           ← проект №1 (ранний скетч развёртки ЦАП)
├── platformio.ini
├── src/main.cpp
├── bench/                   ← проект №2 внутри проекта №1 (измерительная прошивка)
│   ├── platformio.ini
│   └── src/main.cpp
└── pbit/                    ← проект №3 внутри проекта №1 (ручной +/-)
    ├── platformio.ini
    └── src/main.cpp
```

Три проекта были вложены друг в друга, у каждого своя папка `.pio/` (три копии сборки), а у `pbit/` свои `include/`,
`lib/`, `test/`, `.vscode/`. VS Code при открытии `fromesp/` видел только проект №1. Общего кода (пины, ЦАП) между
ними не было, каждый файл заново объявлял `GPIO25`, `GPIO34`.

Теперь это один проект `firmware/`: три прошивки лежат в `src/bench/`, `src/manual/`, `src/sweep/`, выбираются
окружением (`-e bench` и т.д.), а пины описаны один раз в `lib/PbitHw/src/PbitHw.h`.

---

## 4. `platformio.ini` подробно

Формат INI: секции в квадратных скобках, внутри `ключ = значение`, комментарии через `;`. Наш рабочий файл —
`firmware/platformio.ini`; ниже упрощённый пример с пояснениями.

```ini
[platformio]
default_envs = bench          ; что собирать, если не указан -e

[env]                         ; общая часть: наследуется всеми [env:...]
platform = espressif32        ; семейство чипов (лучше закрепить версию, см. ниже)
board = esp32dev              ; конкретная плата: распиновка, размер flash, частота
framework = arduino           ; Arduino API (Serial, dacWrite, ...) поверх ESP-IDF
monitor_speed = 115200        ; скорость монитора порта, бод
; upload_port = /dev/ttyUSB0  ; если плат несколько; иначе берётся первая найденная

[env:bench]                   ; окружение = вариант сборки со своим именем
monitor_speed = 921600        ; переопределяет общее
board_build.f_cpu = 240000000L
build_flags = -O2             ; флаги компилятора
build_src_filter = -<*> +<bench/>     ; какие файлы из src/ брать в этот вариант

[env:manual]
build_src_filter = -<*> +<manual/>
monitor_filters = send_on_enter
monitor_echo = yes
```

Самые нужные параметры:

| ключ | зачем |
|---|---|
| `platform` | `espressif32` — всё семейство ESP32. Можно закрепить версию: `espressif32 @ 6.9.0`. Тогда через год проект соберётся так же |
| `board` | `esp32dev` — обычная DevKit-плата с ESP32-WROOM. Список: `pio boards esp32` |
| `framework` | `arduino` или `espidf`. У нас Arduino, но в `bench` уже прямо вызывается API ESP-IDF (`driver/pulse_cnt.h`) — это можно смешивать |
| `build_flags` | `-O2`, `-DFW_VERSION=\"bench-2\"` (макрос, видимый в коде) |
| `build_src_filter` | какие файлы из `src/` компилировать в это окружение |
| `lib_deps` | сторонние библиотеки, скачиваются сами: `lib_deps = bblanchon/ArduinoJson @ ^7` |
| `monitor_speed`, `monitor_filters`, `monitor_echo` | настройки `pio device monitor` |
| `upload_port`, `monitor_port` | явный порт, если плат несколько |
| `upload_speed` | скорость заливки, по умолчанию 460800 |
| `extends` | `extends = env:bench` — унаследовать другое окружение |

**Окружение (env)** — главная идея. Это именованный вариант сборки. В одном проекте их сколько угодно: измерительная
прошивка, ручная подстройка, отладочная версия с логами, версия для другой платы. Выбираются флагом `-e`.

### Как узнать, какая версия платформы стоит сейчас

```bash
pio pkg list -g --only-platforms        # установленные платформы и их версии
```

Посмотрите версию `espressif32` и запишите её в `platform = espressif32 @ <версия>`. Наша прошивка `bench`
использует новый драйвер `driver/pulse_cnt.h` (ESP-IDF 5, Arduino-ESP32 3.x), поэтому со старой платформой (ядро
Arduino 2.x) она **не соберётся**. Закреплённая версия защищает от этого.

---

## 5. Команды на каждый день

Все команды запускаются **из папки, где лежит `platformio.ini`**. Если `pio` не находится, используйте полный путь
`~/.platformio/penv/bin/pio` или подключите окружение проекта: `source ~/p-bit/env.sh` (в этом терминале оно ставит этот `pio` первым в PATH).

> **Важно: у вас два PlatformIO.** `/usr/bin/pio` — старый 4.3.4 из apt, с новым Python он падает с
> `AttributeError: 'PlatformioCLI' object has no attribute 'resultcallback'`. Рабочий — `~/.platformio/penv/bin/pio`
> (его ставит VS Code). Какой запускается, показывает `which pio`. Старый лучше удалить: `sudo apt remove platformio`.

| команда | что делает |
|---|---|
| `pio run` | собрать окружения из `default_envs` (или все) |
| `pio run -e bench` | собрать только `bench` |
| `pio run -e bench -t upload` | собрать и залить |
| `pio run -e bench -t upload -t monitor` | собрать, залить и сразу открыть монитор |
| `pio device monitor -b 921600` | монитор порта (выход: `Ctrl+C`; справка: `Ctrl+T`, затем `Ctrl+H`) |
| `pio device list` | какие USB-порты видны (`/dev/ttyUSB0` и т.п.) |
| `pio run -t clean` | стереть результаты сборки |
| `pio run -e bench -v` | подробная сборка: видно все команды компилятора |
| `pio run -t size` | сколько flash и RAM занимает прошивка |
| `pio test -e native` | тесты на компьютере (см. ниже) |
| `pio check` | статический анализ кода (cppcheck) |
| `pio pkg update` | обновить платформу и библиотеки проекта (осторожно: может сломать сборку) |
| `pio system prune` | удалить неиспользуемые пакеты и кэш |
| `pio upgrade` | обновить сам PlatformIO |

**Важно для стенда:** пока открыт монитор, порт занят, и ни `upload`, ни Python-скрипт к плате не подключатся.
Сначала `Ctrl+C` в мониторе.

---

## 6. Как начать с нуля (Ubuntu)

### Установка

Вариант A — VS Code: установить расширение **PlatformIO IDE**. Оно само поставит `pio` в `~/.platformio/penv/`.

Вариант B — только терминал (не ставьте PlatformIO через `apt install platformio`: там древняя версия 4.3.4):
```bash
curl -fsSL -o get-platformio.py https://raw.githubusercontent.com/platformio/platformio-core-installer/master/get-platformio.py
python3 get-platformio.py
echo 'export PATH="$HOME/.platformio/penv/bin:$PATH"' >> ~/.bashrc && source ~/.bashrc   # в НАЧАЛО PATH
```

### Доступ к USB-порту (один раз)

```bash
sudo usermod -a -G dialout $USER          # затем выйти из системы и зайти снова
curl -fsSL https://raw.githubusercontent.com/platformio/platformio-core/develop/platformio/assets/system/99-platformio-udev.rules | sudo tee /etc/udev/rules.d/99-platformio-udev.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
```

Если плата на чипе CH340 появляется и сразу пропадает, на Ubuntu её перехватывает служба для шрифта Брайля:
`sudo apt remove brltty`.

### Первый проект

```bash
mkdir blink && cd blink
pio project init --board esp32dev --project-option "framework=arduino"
```
Появятся `platformio.ini`, `src/`, `include/`, `lib/`, `test/`. Положите в `src/main.cpp`:

```cpp
#include <Arduino.h>
void setup() { Serial.begin(115200); pinMode(2, OUTPUT); }
void loop()  { digitalWrite(2, !digitalRead(2)); Serial.println(millis()); delay(500); }
```
и выполните `pio run -t upload -t monitor`. Мигает синий светодиод на GPIO2 и в терминал идут числа — всё работает.

Первая сборка идёт несколько минут (качаются пакеты), следующие — секунды.

---

## 7. Библиотеки: общий код для нескольких прошивок

Всё, что лежит в `lib/<Имя>/`, PlatformIO находит сам, как только в коде есть `#include "<Имя>.h"`. Ничего
прописывать не нужно.

Пример — наша библиотека `lib/PbitHw/` с распиновкой стенда (сейчас в ней только константы).

`lib/PbitHw/src/PbitHw.h`
```cpp
#pragma once
#include <Arduino.h>

namespace pbit {
constexpr int PIN_DAC_A = 25, PIN_DAC_B = 26;   // ЦАП -> вход бита
constexpr int PIN_OUT_A = 34, PIN_OUT_B = 35;   // выход бита -> ESP32 (только вход)
}
```

`src/sweep/main.cpp`
```cpp
#include <Arduino.h>
#include "PbitHw.h"
...
dacWrite(pbit::PIN_DAC_A, v);
n1 += digitalRead(pbit::PIN_OUT_A);
```

Если понадобится общая функция (например, быстрое чтение обоих выходов одним регистром), её объявляют в
`PbitHw.h`, пишут в `lib/PbitHw/src/PbitHw.cpp`, и она становится доступна всем прошивкам.

Так пины объявлены один раз, и при перепайке правится одно место.

---

## 8. Тесты (`test/`)

PlatformIO запускает тесты на фреймворке Unity:
- **на компьютере** (`[env:native]`, `platform = native`) — для чистой логики без железа: разбор команд
  протокола, пересчёт кодов ЦАП. Нужен обычный `gcc` (`sudo apt install build-essential`);
- **на плате** (`pio test -e bench`) — тест заливается в ESP32, результат приходит по USB.

```
test/
└── test_protocol/
    └── test_main.cpp
```
```cpp
#include <unity.h>
#include "Protocol.h"
void test_parse_set() { auto c = parse("set 120 130"); TEST_ASSERT_EQUAL(120, c.a); }
int main() { UNITY_BEGIN(); RUN_TEST(test_parse_set); return UNITY_END(); }
```

Для стенда это не обязательно, но полезно, когда протокол команд начнёт расти.

---

## 9. Что класть в git

Класть: `platformio.ini`, `src/`, `include/`, `lib/`, `test/`.
Не класть: `.pio/` (сборка), `.vscode/c_cpp_properties.json` и `launch.json` (генерируются под конкретный компьютер,
у нас один из них весит 113 КБ).

---

## 10. Частые проблемы

| симптом | что делать |
|---|---|
| `pio: command not found` | `~/.platformio/penv/bin/pio` или `source ~/p-bit/env.sh` (раздел 5) |
| `AttributeError: … 'resultcallback'` | запускается старый `/usr/bin/pio` из apt; `source ~/p-bit/env.sh` или `sudo apt remove platformio` |
| `Permission denied: /dev/ttyUSB0` | группа `dialout` и перелогиниться (раздел 6) |
| `Could not open port … busy` | закрыть монитор PlatformIO или Python-скрипт: `fuser -v /dev/ttyUSB0` |
| `Failed to connect to ESP32: Wrong boot mode` | зажать кнопку **BOOT** на плате, пока идёт `Connecting....` |
| в мониторе мусор вместо текста | не та скорость: `monitor_speed` должен совпадать с `Serial.begin(...)` |
| `driver/pulse_cnt.h: No such file` | старая платформа с Arduino 2.x; нужна версия с Arduino-ESP32 3.x (раздел 4) |
| VS Code подчёркивает `#include` красным, а `pio run` собирает | открыта не та папка; откройте папку с `platformio.ini` |
| `dacWrite` на других пинах не работает | ЦАП у ESP32 только на GPIO25 и GPIO26 |
| GPIO34/35 не выдают сигнал | это пины «только вход», без подтяжки |

---

## 11. Как прошивка и Python делят работу (наша архитектура)

```
Компьютер (Python)                         ESP32 (C++, PlatformIO)
────────────────────                        ───────────────────────
сценарий измерения, анализ,   ── USB ──►    маленький набор команд:
графики, реестр, логи         ◄── текст ──  set, meas, cap, pc, filt, vd, ping
```

Прошивка — «тупой быстрый прибор»: она умеет только то, что требует точного времени (отсчёты с шагом 0.15 мкс,
счёт фронтов PCNT). Вся логика, которую часто меняют, живёт в Python. Поэтому новые виды обработки почти никогда
не требуют перезаливки ESP32.
