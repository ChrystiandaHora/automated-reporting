#!/usr/bin/env python3
"""Serviço da máquina: vigia a origin/main e atualiza a instalação quando o app pede.

Fala com o backend por arquivos em `.nexus-update/`. O container escreve nessa pasta,
então nada lido dela entra em comando: a existência de `pedido.json` só dispara a
atualização para a origin/main.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

INTERVALO_PEDIDO = 2
INTERVALO_FETCH = 300
MAX_COMMITS_NOVIDADES = 60
RAMO = "main"
REMOTO = f"origin/{RAMO}"
ASSUNTO = re.compile(r"^(feat|fix)(?:\(([^)]*)\))?!?:\s*(.+)$")


def gravar(caminho: Path, conteudo: str):
    """Escrita atômica, legível pelo usuário do container."""
    fd, temporario = tempfile.mkstemp(dir=caminho.parent, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as arquivo:
        arquivo.write(conteudo)
    os.chmod(temporario, 0o644)
    os.replace(temporario, caminho)


class Atualizador:
    def __init__(self, repo, modo, contexto=None, python=sys.executable):
        self.repo = Path(repo)
        self.pasta = self.repo / ".nexus-update"
        self.modo = modo
        self.contexto = contexto
        self.python = python
        self.estado = "ocioso"
        self.erro = None
        self.status = {}

    def executar(self, *comando, timeout=60, cwd=None):
        resultado = subprocess.run(
            comando,
            cwd=cwd or self.repo,
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        if resultado.returncode != 0:
            saida = (resultado.stderr or resultado.stdout).strip()
            raise RuntimeError(f"{' '.join(comando)}: {saida[-1500:]}")
        # strip() sem argumento também comeria os separadores \x1f do git log
        return resultado.stdout.strip(" \n")

    def git(self, *args, **kwargs):
        return self.executar("git", *args, **kwargs)

    def motivo_bloqueio(self):
        ramo = self.git("rev-parse", "--abbrev-ref", "HEAD")
        if ramo != RAMO:
            return f"A instalação está na branch '{ramo}'. Volte para a '{RAMO}' para atualizar."
        if self.git("status", "--porcelain", "--untracked-files=no"):
            return "Há alterações locais não commitadas na instalação."
        if self.git("rev-list", "--count", f"{REMOTO}..HEAD") != "0":
            return f"A '{RAMO}' local tem commits que não estão na {REMOTO}."
        return None

    def novidades(self):
        pendentes = set(self.git("rev-list", f"HEAD..{REMOTO}").split())
        log = self.git(
            "log", REMOTO, "--no-merges", f"-n{MAX_COMMITS_NOVIDADES}",
            "--format=%H%x1f%aI%x1f%s%x1f%b%x1e",
        )
        itens = []
        for registro in log.split("\x1e"):
            if not registro.strip():
                continue
            sha, data, assunto, corpo = registro.strip("\n").split("\x1f")
            achado = ASSUNTO.match(assunto)
            if not achado:
                continue
            tipo, escopo, titulo = achado.groups()
            linhas = [
                linha for linha in corpo.splitlines()
                if not linha.lower().startswith("co-authored-by:")
            ]
            itens.append({
                "hash": sha,
                "data": data,
                "tipo": tipo,
                "escopo": escopo,
                "titulo": titulo,
                "corpo": "\n".join(linhas).strip(),
                "instalado": sha not in pendentes,
            })
        return itens

    def coletar(self, buscar=True):
        """Atualiza o retrato do repositório. Sem rede, mantém o que já se sabe."""
        falha = None
        if buscar:
            try:
                self.git("fetch", "--quiet", "origin", RAMO)
            except Exception as e:
                falha = f"Não foi possível consultar o repositório remoto: {e}"
        atras = int(self.git("rev-list", "--count", f"HEAD..{REMOTO}"))
        self.status = {
            "commit_local": self.git("rev-parse", "HEAD"),
            "commit_remoto": self.git("rev-parse", REMOTO),
            "behind_count": atras,
            "bloqueio": self.motivo_bloqueio() if atras else None,
            "novidades": self.novidades(),
            "falha_consulta": falha,
        }
        self.publicar()

    def publicar(self):
        retrato = {**self.status, "estado": self.estado, "erro": self.erro}
        gravar(self.pasta / "status.json", json.dumps(retrato, ensure_ascii=False))

    def aplicar(self, anterior):
        if self.modo == "docker":
            docker = ["docker"] + (["--context", self.contexto] if self.contexto else []) + ["compose"]
            self.executar(*docker, "build", timeout=1800)
            self.executar(*docker, "up", "-d", timeout=600)
            # O nginx resolve o IP do backend só na subida
            self.executar(*docker, "restart", "frontend", timeout=120)
            return
        mudados = self.git("diff", "--name-only", anterior, "HEAD").splitlines()
        if "backend/requirements.txt" in mudados:
            self.executar(self.python, "-m", "pip", "install", "-r", "backend/requirements.txt", timeout=1800)
        if {"frontend/package.json", "frontend/package-lock.json"} & set(mudados):
            self.executar("npm", "install", timeout=1800, cwd=self.repo / "frontend")

    def atualizar(self):
        """Leva a instalação até a origin/main. Devolve True se atualizou."""
        self.estado, self.erro = "atualizando", None
        self.publicar()
        # Só some depois de publicar o estado, para o app nunca ver o intervalo como "ocioso"
        (self.pasta / "pedido.json").unlink(missing_ok=True)

        anterior = None
        try:
            self.git("fetch", "--quiet", "origin", RAMO)
            bloqueio = self.motivo_bloqueio()
            if bloqueio:
                raise RuntimeError(bloqueio)
            anterior = self.git("rev-parse", "HEAD")
            self.git("merge", "--ff-only", REMOTO)
            self.aplicar(anterior)
        except Exception as e:
            self.estado, self.erro = "erro", str(e)
            if anterior:
                # --keep preserva o que não foi commitado; assim o aviso de atualização volta
                self.git("reset", "--keep", anterior)
            self.coletar(buscar=False)
            return False
        self.estado = "ocioso"
        self.coletar(buscar=False)
        return True

    def _bater_coracao(self):
        while True:
            gravar(self.pasta / "heartbeat", str(time.time()))
            time.sleep(INTERVALO_PEDIDO)

    def rodar(self):
        self.pasta.mkdir(exist_ok=True)
        # Thread própria: o build bloqueia o laço principal por vários minutos
        threading.Thread(target=self._bater_coracao, daemon=True).start()
        proximo_fetch = 0.0
        while True:
            try:
                if (self.pasta / "pedido.json").exists():
                    if self.atualizar():
                        return  # o systemd reinicia já com o código novo
                if time.monotonic() >= proximo_fetch:
                    proximo_fetch = time.monotonic() + INTERVALO_FETCH
                    self.coletar()
            except Exception as e:
                print(f"[Atualizador] {e}", flush=True)
            time.sleep(INTERVALO_PEDIDO)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modo", choices=("docker", "dev"), required=True)
    parser.add_argument("--contexto", help="contexto do Docker onde o Nexus roda")
    parser.add_argument("--python", default=sys.executable, help="Python do backend (modo dev)")
    args = parser.parse_args()
    repo = Path(__file__).resolve().parent.parent
    Atualizador(repo, args.modo, args.contexto, args.python).rodar()


if __name__ == "__main__":
    main()
