#!/usr/bin/env bash
# Instala o serviço de usuário que atualiza o Nexus a partir da origin/main.
#
#   ./atualizador/instalar.sh [--modo docker|dev] [--contexto NOME] [--python CAMINHO]
#   ./atualizador/instalar.sh --desinstalar
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
SERVICO=nexus-atualizador.service
UNIDADE="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/$SERVICO"
MODO="" CONTEXTO="" PYTHON=""

while [ $# -gt 0 ]; do
    case "$1" in
        --modo) MODO="$2"; shift 2 ;;
        --contexto) CONTEXTO="$2"; shift 2 ;;
        --python) PYTHON="$2"; shift 2 ;;
        --desinstalar)
            systemctl --user disable --now "$SERVICO" 2>/dev/null || true
            rm -f "$UNIDADE"
            systemctl --user daemon-reload
            echo "Atualizador removido."
            exit 0 ;;
        *) echo "Opção desconhecida: $1" >&2; exit 1 ;;
    esac
done

# Contexto do Docker onde já existem containers deste projeto
contexto_do_projeto() {
    command -v docker >/dev/null || return 0
    for c in $(docker context ls --format '{{.Name}}'); do
        if [ -n "$(docker --context "$c" ps -aq --filter "label=com.docker.compose.project.working_dir=$REPO" 2>/dev/null)" ]; then
            echo "$c"
            return 0
        fi
    done
}

if [ -z "$MODO" ]; then
    CONTEXTO="${CONTEXTO:-$(contexto_do_projeto)}"
    if [ -n "$CONTEXTO" ]; then MODO=docker; else MODO=dev; fi
elif [ "$MODO" = docker ] && [ -z "$CONTEXTO" ]; then
    CONTEXTO="$(contexto_do_projeto)"
    CONTEXTO="${CONTEXTO:-$(docker context show)}"
fi

case "$MODO" in
    docker) ARGUMENTOS="--modo docker --contexto $CONTEXTO" ;;
    dev)
        if [ -z "$PYTHON" ]; then
            if [ -x "$REPO/.venv/bin/python" ]; then PYTHON="$REPO/.venv/bin/python"; else PYTHON="$(command -v python3)"; fi
        fi
        ARGUMENTOS="--modo dev --python \"$PYTHON\"" ;;
    *) echo "Modo inválido: $MODO (use docker ou dev)" >&2; exit 1 ;;
esac

mkdir -p "$(dirname "$UNIDADE")" "$REPO/.nexus-update"
cat > "$UNIDADE" <<UNIT
[Unit]
Description=Atualizador do Nexus

[Service]
ExecStart="$(command -v python3)" "$REPO/atualizador/atualizador.py" $ARGUMENTOS
Environment="PATH=$PATH"
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
UNIT

systemctl --user daemon-reload
systemctl --user enable "$SERVICO"
systemctl --user restart "$SERVICO"

echo "Atualizador instalado: modo $MODO${CONTEXTO:+, contexto Docker $CONTEXTO}."
echo "Logs: journalctl --user -u $SERVICO -f"
if [ "$MODO" = docker ]; then
    echo "Reconstrua uma vez para o app enxergar o serviço: docker --context $CONTEXTO compose up -d --build"
fi
