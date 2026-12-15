# Окружение проекта p-bit. Подключить в текущем терминале:
#     source ~/p-bit/env.sh          (или: . env.sh из корня проекта)
# Чтобы подключалось само в каждом новом терминале, один раз:
#     echo 'source /home/egor/p-bit/env.sh' >> ~/.bashrc
#
# Что даёт:
#   pbit …        вместо python3 -m pbit …  (работает из любой папки)
#   pio           — свежий PlatformIO из ~/.platformio/penv, а не старый 4.3.4 из apt (/usr/bin/pio)
#   cdp           перейти в корень проекта

# корень проекта = папка, где лежит этот файл (работает в bash и zsh)
if [ -n "${BASH_SOURCE:-}" ]; then
    PBIT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
else
    PBIT_ROOT="$(cd "$(dirname "$0")" && pwd)"
fi
export PBIT_ROOT

# PlatformIO из penv — в начало PATH, чтобы он побеждал /usr/bin/pio
if [ -d "$HOME/.platformio/penv/bin" ]; then
    case ":$PATH:" in
        *":$HOME/.platformio/penv/bin:"*) ;;
        *) export PATH="$HOME/.platformio/penv/bin:$PATH" ;;
    esac
fi
hash -r 2>/dev/null

# pbit: системный python3 (в нём numpy/scipy/pyserial); другой python: export PBIT_PYTHON=/путь/к/python3
pbit() { PYTHONPATH="$PBIT_ROOT${PYTHONPATH:+:$PYTHONPATH}" "${PBIT_PYTHON:-/usr/bin/python3}" -m pbit "$@"; }
cdp() { cd "$PBIT_ROOT" || return; }
