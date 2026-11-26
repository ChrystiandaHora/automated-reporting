"""Conversa com o serviço da máquina (`atualizador/`) por arquivos compartilhados.

O backend não executa git: em Docker ele não enxerga o repositório.
"""

import json
import os
import time
from pathlib import Path

HEARTBEAT_VALIDADE = 30


def _pasta() -> Path:
    padrao = Path(__file__).resolve().parent.parent / ".nexus-update"
    return Path(os.environ.get("NEXUS_UPDATE_DIR") or padrao)


def ler_status() -> dict:
    status = {
        "atualizador_ativo": False,
        "has_update": False,
        "behind_count": 0,
        "commit_local": None,
        "commit_remoto": None,
        "estado": "ocioso",
        "erro": None,
        "bloqueio": None,
        "falha_consulta": None,
        "novidades": [],
    }
    pasta = _pasta()
    try:
        status.update(json.loads((pasta / "status.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    try:
        batida = float((pasta / "heartbeat").read_text())
        status["atualizador_ativo"] = time.time() - batida < HEARTBEAT_VALIDADE
    except (OSError, ValueError):
        pass
    status["has_update"] = status["behind_count"] > 0
    if (pasta / "pedido.json").exists() and status["estado"] != "atualizando":
        status["estado"] = "solicitado"
    return status


def motivo_recusa(status: dict, jobs_rodando: int):
    """(código HTTP, mensagem) quando a atualização não pode começar; senão None."""
    if not status["atualizador_ativo"]:
        return 503, "O serviço de atualização não está rodando nesta máquina."
    if status["estado"] in ("solicitado", "atualizando"):
        return 409, "Já existe uma atualização em andamento."
    if not status["has_update"]:
        return 409, "O sistema já está atualizado."
    if status["bloqueio"]:
        return 409, status["bloqueio"]
    if jobs_rodando:
        return 409, f"Há {jobs_rodando} tarefa(s) em execução na fila. Aguarde terminar para atualizar."
    return None


def solicitar():
    (_pasta() / "pedido.json").write_text("{}", encoding="utf-8")
