# Окружение проекта p-bit. Подключается только в текущем терминале, остальную систему не трогает:
#     source ~/p-bit/env.sh          (или: . env.sh из корня проекта)
# Выключить без закрытия терминала:  pbit_off
#
# Что даёт:
#   pbit …        вместо python3 -m pbit …  (работает из любой папки)
#   Tab           подсказки: команды, флаги, номера битов из реестра, папки прогонов, скрипты из scripts/
#   pio           свежий PlatformIO из ~/.platformio/penv, а не старый 4.3.4 из apt (/usr/bin/pio)
#   cdp           перейти в корень проекта
#   (pbit)        в начале строки приглашения — видно, что окружение включено

# корень проекта = папка, где лежит этот файл (bash и zsh)
if [ -n "${BASH_SOURCE:-}" ]; then
    PBIT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
else
    PBIT_ROOT="$(cd "$(dirname "$0")" && pwd)"
fi
export PBIT_ROOT

if [ -z "${_PBIT_ACTIVE:-}" ]; then
    _PBIT_ACTIVE=1
    _PBIT_OLD_PATH="$PATH"
    _PBIT_OLD_PS1="${PS1:-}"
    # PlatformIO из penv — в начало PATH, чтобы он побеждал /usr/bin/pio
    [ -d "$HOME/.platformio/penv/bin" ] && export PATH="$HOME/.platformio/penv/bin:$PATH"
    PS1="(pbit) ${PS1:-}"
fi
hash -r 2>/dev/null

# pbit: системный python3 (в нём numpy/scipy/pyserial); другой python: export PBIT_PYTHON=/путь/к/python3
pbit() { PYTHONPATH="$PBIT_ROOT${PYTHONPATH:+:$PYTHONPATH}" "${PBIT_PYTHON:-/usr/bin/python3}" -m pbit "$@"; }
cdp() { cd "$PBIT_ROOT" || return; }

pbit_off() {
    [ -n "${_PBIT_ACTIVE:-}" ] || return 0
    export PATH="$_PBIT_OLD_PATH"; PS1="$_PBIT_OLD_PS1"; hash -r 2>/dev/null
    [ -n "${BASH_VERSION:-}" ] && complete -r pbit 2>/dev/null
    unset -f pbit cdp pbit_off _pbit_complete 2>/dev/null
    unset _PBIT_ACTIVE _PBIT_OLD_PATH _PBIT_OLD_PS1 _PBIT_CMDS _PBIT_OPTS PBIT_ROOT
}

# ---------------------------------------------------------------- подсказки по Tab (bash)
if [ -n "${BASH_VERSION:-}" ]; then
    # список команд и флагов берём из самой программы (pbit/cli.py), чтобы новые команды появлялись сами
    unset _PBIT_OPTS; declare -gA _PBIT_OPTS
    _PBIT_CMDS=""
    while read -r _c _o; do
        [ -n "$_c" ] || continue
        _PBIT_CMDS="$_PBIT_CMDS $_c"; _PBIT_OPTS[$_c]="$_o -h --help"
    done < <(PYTHONPATH="$PBIT_ROOT" "${PBIT_PYTHON:-/usr/bin/python3}" - 2>/dev/null <<'PY'
import argparse
from pbit.cli import build_parser
sub = next(a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction))
for name, sp in sub.choices.items():
    print(name, " ".join(o for a in sp._actions for o in a.option_strings if o not in ("-h", "--help")))
PY
)
    unset _c _o

    _pbit_complete() {
        local cur prev cmd w i
        cur="${COMP_WORDS[COMP_CWORD]}"; prev="${COMP_WORDS[COMP_CWORD-1]}"
        COMPREPLY=()
        for ((i = 1; i < COMP_CWORD; i++)); do
            w="${COMP_WORDS[i]}"
            if [ "$w" = "--port" ]; then ((i++)); continue; fi
            if [[ " $_PBIT_CMDS " == *" $w "* ]]; then cmd="$w"; break; fi
        done
        if [ "$prev" = "--port" ]; then
            COMPREPLY=($(compgen -W "$(ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null)" -- "$cur")); return
        fi
        if [ -z "$cmd" ]; then
            COMPREPLY=($(compgen -W "$_PBIT_CMDS --port -h --help" -- "$cur")); return
        fi
        local bits
        bits="$(cut -d, -f4 "$PBIT_ROOT/data/registry.csv" 2>/dev/null | tail -n +2 | sort -u | tr '\n' ' ')"
        case "$prev" in
            --dir)  if [ "$cmd" = couple ]; then COMPREPLY=($(compgen -W "AB BA both" -- "$cur"));
                    else compopt -o filenames; COMPREPLY=($(compgen -d -- "$cur")); fi; return ;;
            --R)    COMPREPLY=($(compgen -W "inf 2M 1M 470k 330k 220k 100k 47k" -- "$cur")); return ;;
            --Rs)   COMPREPLY=($(compgen -W "10k 4.7k 0" -- "$cur")); return ;;
            --bit|--bits) COMPREPLY=($(compgen -W "$bits" -- "$cur")); return ;;
            --cmd)  COMPREPLY=($(compgen -W "$_PBIT_CMDS" -- "$cur")); return ;;
            --note|--vswing|--drift-min|--sim-jpar|--sim-eta|-n) return ;;
        esac
        if [[ "$cur" == -* ]]; then
            COMPREPLY=($(compgen -W "${_PBIT_OPTS[$cmd]}" -- "$cur")); return
        fi
        case "$cmd" in
            measure|couple|register)
                if [ "$cmd" = register ] && [ "$prev" = register ]; then
                    compopt -o filenames; COMPREPLY=($(compgen -d -- "$cur")); return
                fi
                COMPREPLY=($(compgen -W "$bits -" -- "$cur")) ;;
            analyze|couple-analyze)
                compopt -o filenames; COMPREPLY=($(compgen -d -- "$cur")) ;;
            run)
                if [ "$prev" = run ]; then
                    local s; s="$(cd "$PBIT_ROOT/scripts" 2>/dev/null && ls *.py 2>/dev/null | grep -v '^_' | sed 's/\.py$//')"
                    COMPREPLY=($(compgen -W "$s" -- "$cur"))
                else
                    compopt -o default
                fi ;;
        esac
    }
    complete -F _pbit_complete pbit
fi

echo "p-bit: окружение включено ($PBIT_ROOT). Команды: pbit <Tab>, cdp, pbit_off. pio: $(command -v pio)"
