import os
import json
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from typing import Optional, List

from fastapi import FastAPI, Depends, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
import evidencia_imagem
from pydantic import BaseModel
from sqlalchemy.orm import Session
from dotenv import load_dotenv
from concurrency import get_concurrency_config
from status_munka import STATUS_MAP, eh_concluido, listar_catalogo

load_dotenv()


def _obter_caminho_config_persistente() -> str:
    db_url = os.environ.get("DATABASE_URL", "sqlite:///nexus.db")
    db_dir = "."
    if db_url.startswith("sqlite:///"):
        db_path = db_url[10:]
        if "/" in db_path or "\\" in db_path:
            db_dir = os.path.dirname(db_path) or "."
    return os.path.join(db_dir, "config_persistente.json")


def carregar_config_persistente():
    caminho = _obter_caminho_config_persistente()
    if os.path.exists(caminho):
        try:
            with open(caminho, "r", encoding="utf-8") as f:
                config_data = json.load(f)
                for k, v in config_data.items():
                    if v is not None:
                        os.environ[k] = str(v)
        except Exception as e:
            print(f"Erro ao carregar configuracoes persistentes: {e}")


carregar_config_persistente()


def obter_config_valores() -> dict:
    config_valores = {
        "GEMINI_API_KEY": os.environ.get("GEMINI_API_KEY", ""),
        "MUNKA_URL": os.environ.get("MUNKA_URL", ""),
        "MUNKA_USER": os.environ.get("MUNKA_USER", ""),
        "MUNKA_PASS": os.environ.get("MUNKA_PASS", ""),
        "GITLAB_TOKEN": os.environ.get("GITLAB_TOKEN", ""),
        "GITLAB_URL": os.environ.get("GITLAB_URL", ""),
        "MUNKA_CARGO": os.environ.get("MUNKA_CARGO", "9"),
        "MUNKA_NIVEL": os.environ.get("MUNKA_NIVEL", "3"),
        "MUNKA_RESPONSAVEL": os.environ.get("MUNKA_RESPONSAVEL", ""),
        "MUNKA_PRODUTO": os.environ.get("MUNKA_PRODUTO", "[DESENV] MUNKA"),
        "MUNKA_PROJETO": os.environ.get("MUNKA_PROJETO", "MUNKA Multicontrato"),
        "MUNKA_STATUS_ID": os.environ.get("MUNKA_STATUS_ID", "17"),
        "MUNKA_DATA_INICIO": os.environ.get("MUNKA_DATA_INICIO", "08:00"),
        "MUNKA_DATA_FIM": os.environ.get("MUNKA_DATA_FIM", "18:00"),
    }
    caminho = _obter_caminho_config_persistente()
    if os.path.exists(caminho):
        try:
            with open(caminho, "r", encoding="utf-8") as f:
                config_data = json.load(f)
                for k, v in config_data.items():
                    if v is not None:
                        config_valores[k] = str(v)
        except Exception as e:
            print(f"Erro ao ler configuracoes persistentes dinamicamente: {e}")
    return config_valores


from database import engine, get_db, Base, SessionLocal, _aplicar_migracoes
import models
from gitlab_service import obter_metadados_commit, obter_diff_commit, testar_conexao_gitlab
from gemini_service import analisar_diff
from evidence_generator import gerar_html_evidencia
from automation import MunkaAutomation
from celery_app import celery_app
from celery.result import AsyncResult
from celery_tasks import analisar_commit_task, enviar_atividade_task
from model_rate_limiter import rate_limiter

Base.metadata.create_all(bind=engine)
_aplicar_migracoes(engine)


def _seed_git_accounts_se_necessario():
    """Cria conta inicial caso a tabela git_accounts esteja vazia a partir do .env."""
    with SessionLocal() as db:
        try:
            qtd = db.query(models.GitAccount).count()
            if qtd == 0:
                cfg = obter_config_valores()
                url = cfg.get("GITLAB_URL") or ""
                token = cfg.get("GITLAB_TOKEN") or ""
                if url or token:
                    conta_padrao = models.GitAccount(
                        nome="GitLab Principal (.env)",
                        url=url.strip().rstrip("/"),
                        token=token.strip(),
                        padrao=True,
                        criado_em=datetime.now().isoformat(),
                    )
                    db.add(conta_padrao)
                    db.commit()
                    print("[GitAccount] Conta inicial criada a partir do .env", flush=True)
        except Exception as e:
            print(f"[GitAccount] Erro ao verificar/seed contas: {e}", flush=True)


_seed_git_accounts_se_necessario()

app = FastAPI(
    title="Nexus API",
    description="Plataforma de Inteligência e Automação de Apontamentos (GitLab + Gemini AI + Portal de Faturamento)",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost",
        "http://localhost:80",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─── Request/Response Schemas ───────────────────────────────────────────────


class GitAccountCreate(BaseModel):
    nome: str
    url: str
    token: str
    padrao: bool = False


class GitAccountUpdate(BaseModel):
    nome: Optional[str] = None
    url: Optional[str] = None
    token: Optional[str] = None
    padrao: Optional[bool] = None


class GitAccountResponse(BaseModel):
    id: int
    nome: str
    url: str
    token_mascarado: str
    padrao: bool
    criado_em: Optional[str] = None


class ImportarRequest(BaseModel):
    commit_hash: str
    gitlab_url: Optional[str] = None
    token: Optional[str] = None
    project_path: Optional[str] = None
    git_account_id: Optional[int] = None


class AnalisarRequest(BaseModel):
    forcar: bool = False  # ignora cache se True


class AtualizarAtividadesRequest(BaseModel):
    atividades: list
    complexidade_global: Optional[str] = None


class EnviarRequest(BaseModel):
    atividade_idx: int
    cargo: str = "9"
    nivel: str = "3"
    responsavel: str = ""
    produto: str = "[DESENV] MUNKA"
    projeto: str = "MUNKA Multicontrato"
    status_id: str = "17"
    headless: bool = True
    gitlab_url: Optional[str] = None


class PreviewEvidenciaRequest(BaseModel):
    atividade: dict
    projeto: Optional[str] = None


class ImagemAtividadeRequest(BaseModel):
    data_base64: str
    nome_original: Optional[str] = None


class AtualizarCommitRequest(BaseModel):
    data: Optional[str] = None
    projeto: Optional[str] = None
    autor: Optional[str] = None
    mensagem: Optional[str] = None


class ConfiguracaoRequest(BaseModel):
    gemini_api_key: Optional[str] = None
    munka_url: Optional[str] = None
    munka_user: Optional[str] = None
    munka_pass: Optional[str] = None
    gitlab_token: Optional[str] = None
    gitlab_url: Optional[str] = None
    munka_cargo: Optional[str] = None
    munka_nivel: Optional[str] = None
    munka_responsavel: Optional[str] = None
    munka_produto: Optional[str] = None
    munka_projeto: Optional[str] = None
    munka_status_id: Optional[str] = None
    munka_data_inicio: Optional[str] = None
    munka_data_fim: Optional[str] = None


class FilaAnaliseRequest(BaseModel):
    commit_ids: list[str]
    modelo: str = "Gemini 3.8 Flash"


class NotificacoesLidasRequest(BaseModel):
    job_ids: list[int]


class FilaEnvioRequest(BaseModel):
    commit_id: str
    atividade_idx: int


class FilaEnvioLoteRequest(BaseModel):
    commit_ids: list[str]
    forcar_reenvio: bool = False


class AjusteTarefasRequest(BaseModel):
    historico_ids: list[int]
    cargo: Optional[str] = None
    nivel: Optional[str] = None
    responsavel: Optional[str] = None
    produto: Optional[str] = None
    tipo: Optional[str] = None
    projeto: Optional[str] = None
    status: Optional[str] = None
    status_id: Optional[str] = None


# ─── Helpers ────────────────────────────────────────────────────────────────


def _extrair_metadados_diff(
    diff_text: str, filename: str = ""
) -> tuple[str, str, str, str]:
    """Extract SHA, date, project, and author from raw diff text.

    Parses common git diff header patterns to recover commit metadata.
    Falls back to the filename for the date and empty strings for project/author
    when the respective fields are not present in the diff text.

    Args:
        diff_text: Raw diff content, optionally containing git log headers
            (commit, Author, Date, Project lines).
        filename: Optional filename hint used to extract the date when the
            diff header does not contain a Date line
            (expects pattern ``diff_commits_YYYY_MM_DD``).

    Returns:
        A 4-tuple ``(sha, data_dd_mm_yyyy, projeto, autor)`` where
        ``sha`` is the full or short commit hash (``"sem_sha"`` when not
        found), ``data_dd_mm_yyyy`` is the commit date formatted as
        ``DD/MM/YYYY``, ``projeto`` is the project path, and ``autor`` is
        the commit author name.
    """
    sha = "sem_sha"
    sha_match = re.search(r"\b([0-9a-fA-F]{40})\b", diff_text)
    if sha_match:
        sha = sha_match.group(1)
    else:
        sha_match = re.search(r"^commit\s+([0-9a-fA-F]{7,40})", diff_text, re.MULTILINE)
        if sha_match:
            sha = sha_match.group(1)

    data_formatada = None
    date_match = re.search(r"Date:\s+(.+)", diff_text)
    if date_match:
        date_str = date_match.group(1).strip()
        for fmt in ("%a %b %d %H:%M:%S %Y", "%Y-%m-%d"):
            try:
                clean = re.sub(r"\s+[-+]\d{4}$", "", date_str)
                dt = datetime.strptime(clean, fmt)
                data_formatada = dt.strftime("%d/%m/%Y")
                break
            except Exception:
                continue
    if not data_formatada:
        m = re.search(r"diff_commits_(\d{4})_(\d{2})_(\d{2})", filename)
        if m:
            data_formatada = f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
        else:
            data_formatada = datetime.now().strftime("%d/%m/%Y")

    project_match = re.search(r"Project:\s+(.+)", diff_text)
    projeto = project_match.group(1).strip() if project_match else ""

    autor_match = re.search(r"Author:\s+(.+?)\s*<", diff_text)
    autor = autor_match.group(1).strip() if autor_match else ""

    return sha, data_formatada, projeto, autor


def _update_env(key: str, value: str):
    """Persist an environment variable to the local .env file and the persistent config.json,
    then update the current process.
    """
    # 1. Atualiza .env local se possivel (desenvolvimento local)
    env_path = ".env"
    try:
        lines = []
        if os.path.exists(env_path):
            with open(env_path, "r", encoding="utf-8") as f:
                lines = f.readlines()
        found = False
        for i, line in enumerate(lines):
            if line.strip().startswith(f"{key}="):
                lines[i] = f"{key}={value}\n"
                found = True
                break
        if not found:
            lines.append(f"{key}={value}\n")
        with open(env_path, "w", encoding="utf-8") as f:
            f.writelines(lines)
    except Exception:
        pass  # Ignora erros se .env no container for read-only

    # 2. Atualiza no processo atual
    os.environ[key] = value

    # 3. Salva no arquivo de configuracao persistente (/data/config_persistente.json no Docker)
    caminho_persistente = _obter_caminho_config_persistente()
    config_data = {}
    if os.path.exists(caminho_persistente):
        try:
            with open(caminho_persistente, "r", encoding="utf-8") as f:
                config_data = json.load(f)
        except Exception:
            pass
    config_data[key] = value
    try:
        with open(caminho_persistente, "w", encoding="utf-8") as f:
            json.dump(config_data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Erro ao salvar configuracao persistente em {caminho_persistente}: {e}")


def _injetar_status_envio(commit_id: str, atividades: list, db: Session) -> list:
    historico = db.query(models.Historico).filter_by(commit_id=commit_id).all()
    envios_por_titulo = {}
    for h in historico:
        envios_por_titulo[h.titulo] = envios_por_titulo.get(h.titulo, 0) + 1

    for atv in atividades:
        titulo = atv.get("titulo", "")
        if envios_por_titulo.get(titulo, 0) > 0:
            atv["enviado"] = True
            envios_por_titulo[titulo] -= 1
        else:
            atv["enviado"] = False
    return atividades


# ─── Endpoints: Commits ─────────────────────────────────────────────────────


@app.get("/commits")
def listar_commits(db: Session = Depends(get_db)):
    """List all imported commits ordered by most-recently imported first.

    Returns:
        A JSON array where each element contains ``id``, ``data``,
        ``projeto``, ``autor``, ``mensagem``, ``importado_em``, ``analisado``,
        and activities billing metrics.
    """
    commits = db.query(models.Commit).order_by(models.Commit.importado_em.desc()).all()
    result = []
    for c in commits:
        analise = db.query(models.Analise).filter_by(commit_id=c.id).first()
        atividades_total = 0
        atividades_enviadas = 0
        atividades_sem_print = 0
        hpa_total = 0.0
        hpa_enviado = 0.0
        if analise:
            try:
                atividades = json.loads(analise.atividades_json)
                atividades_total = len(atividades)
                hpa_total = sum(float(a.get("hpa", 0) or 0) for a in atividades)

                historicos = db.query(models.Historico).filter_by(commit_id=c.id).all()
                envios_por_titulo = {}
                for h in historicos:
                    envios_por_titulo[h.titulo] = envios_por_titulo.get(h.titulo, 0) + 1

                for a in atividades:
                    titulo = a.get("titulo", "")
                    hpa = float(a.get("hpa", 0) or 0)
                    if envios_por_titulo.get(titulo, 0) > 0:
                        atividades_enviadas += 1
                        hpa_enviado += hpa
                        envios_por_titulo[titulo] -= 1
                    elif evidencia_imagem.pendencia(a):
                        atividades_sem_print += 1
            except Exception:
                pass

        diff_preview = ""
        if c.diff_raw:
            marker = "--- DIFF COMEÇA AQUI ---"
            idx = c.diff_raw.find(marker)
            if idx != -1:
                raw = c.diff_raw[idx + len(marker) :].strip()
                lines = [
                    l
                    for l in raw.split("\n")
                    if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))
                ][:4]
                diff_preview = "\n".join(lines)

        result.append(
            {
                "id": c.id,
                "data": c.data,
                "projeto": c.projeto,
                "autor": c.autor,
                "mensagem": c.mensagem,
                "importado_em": c.importado_em,
                "analisado": analise is not None,
                "atividades_total": atividades_total,
                "atividades_enviadas": atividades_enviadas,
                "atividades_sem_print": atividades_sem_print,
                "hpa_total": hpa_total,
                "hpa_enviado": hpa_enviado,
                "diff_preview": diff_preview,
            }
        )
    return result


@app.get("/commits/stats")
def obter_estatisticas_commits(db: Session = Depends(get_db)):
    """Retorna o quantitativo de tarefas por código de serviço agregadas por mês e no total."""
    commits = db.query(models.Commit).all()

    by_month = {}
    totals_codes = {}
    total_tasks_global = 0
    total_hpa_global = 0.0

    for c in commits:
        analise = db.query(models.Analise).filter_by(commit_id=c.id).first()
        if not analise:
            continue

        mes_ano = "Outros"
        if c.diff_raw:
            match_data = re.search(r"^Date:\s*(.+)$", c.diff_raw, re.MULTILINE)
            if match_data:
                try:
                    dt = datetime.strptime(match_data.group(1).strip(), "%d/%m/%Y %H:%M:%S")
                    mes_ano = dt.strftime("%m/%Y")
                except Exception:
                    pass

        if mes_ano == "Outros" and c.data:
            parts = c.data.split("/")
            if len(parts) == 3:
                mes_ano = f"{parts[1]}/{parts[2]}"

        if mes_ano == "Outros" and c.importado_em:
            try:
                dt = datetime.fromisoformat(c.importado_em)
                mes_ano = dt.strftime("%m/%Y")
            except Exception:
                pass

        try:
            atividades = json.loads(analise.atividades_json)
        except Exception:
            continue

        if mes_ano not in by_month:
            by_month[mes_ano] = {"codes": {}, "total_tasks": 0, "total_hpa": 0.0}

        for atv in atividades:
            codigo = atv.get("codigo_id") or atv.get("codigo") or "não_definido"
            hpa = float(atv.get("hpa", 0) or 0)

            if codigo not in by_month[mes_ano]["codes"]:
                by_month[mes_ano]["codes"][codigo] = {"count": 0, "hpa": 0.0}
            by_month[mes_ano]["codes"][codigo]["count"] += 1
            by_month[mes_ano]["codes"][codigo]["hpa"] = round(by_month[mes_ano]["codes"][codigo]["hpa"] + hpa, 2)
            by_month[mes_ano]["total_tasks"] += 1
            by_month[mes_ano]["total_hpa"] = round(by_month[mes_ano]["total_hpa"] + hpa, 2)

            if codigo not in totals_codes:
                totals_codes[codigo] = {"count": 0, "hpa": 0.0}
            totals_codes[codigo]["count"] += 1
            totals_codes[codigo]["hpa"] = round(totals_codes[codigo]["hpa"] + hpa, 2)
            total_tasks_global += 1
            total_hpa_global = round(total_hpa_global + hpa, 2)

    months_sorted = sorted(list(by_month.keys()), reverse=True)

    return {
        "months": months_sorted,
        "by_month": by_month,
        "totals": {
            "codes": totals_codes,
            "total_tasks": total_tasks_global,
            "total_hpa": total_hpa_global,
        },
    }


@app.post("/commits/importar", status_code=201)
def importar_commit(req: ImportarRequest, db: Session = Depends(get_db)):
    """Import a GitLab commit into the local database.

    Fetches commit metadata and the raw diff from GitLab using the provided
    credentials.  If the commit (matched by full or 8-character short SHA)
    already exists, returns early without creating a duplicate.

    Returns:
        ``{"id": "<full-sha>", "ja_existia": false}`` on successful import,
        or ``{"id": "<full-sha>", "ja_existia": true}`` when the commit was
        already present.

    Raises:
        HTTPException: 400 when GitLab metadata or diff retrieval fails.
    """
    cfg = obter_config_valores()

    gitlab_url = (req.gitlab_url or "").strip()
    token = (req.token or "").strip()
    project_path = (req.project_path or "").strip()

    # 1. Se informou explicitamente a conta Git pelo ID
    if req.git_account_id:
        conta = db.query(models.GitAccount).filter_by(id=req.git_account_id).first()
        if conta:
            token = conta.token
            if not gitlab_url:
                gitlab_url = conta.url

    commit_hash = req.commit_hash.strip()
    # Tenta extrair da URL completa do GitLab: https://gitlab.exemplo.com/grupo/projeto/-/commit/ee91a8e2...
    url_match = re.search(
        r"(https?://[^/]+)/(.+?)/(?:-/)?commit/([0-9a-fA-F]{6,64})", commit_hash
    )
    if url_match:
        url_extracted = url_match.group(1)
        project_extracted = url_match.group(2)
        sha_extracted = url_match.group(3)
        commit_hash = sha_extracted
        gitlab_url = url_extracted
        project_path = project_extracted

        # 2. Se não selecionou conta explicitamente, tenta auto-match de conta pelo domínio da URL
        if not req.git_account_id:
            conta_correspondente = db.query(models.GitAccount).filter(
                models.GitAccount.url.ilike(f"{url_extracted}%")
            ).first()
            if conta_correspondente:
                token = conta_correspondente.token
    else:
        # Fallback para extração simples de SHA caso venha algo como /commit/sha no final
        sha_match = re.search(r"/commit/([0-9a-fA-F]{6,64})", commit_hash)
        if sha_match:
            commit_hash = sha_match.group(1)

    # 3. Se ainda não tem token ou URL, tenta a conta padrão cadastrada
    if not token:
        conta_padrao = db.query(models.GitAccount).filter_by(padrao=True).first()
        if conta_padrao:
            token = conta_padrao.token
            if not gitlab_url:
                gitlab_url = conta_padrao.url

    # 4. Fallback final para .env
    if not gitlab_url:
        gitlab_url = cfg.get("GITLAB_URL")
    if not token:
        token = cfg.get("GITLAB_TOKEN")

    if not gitlab_url or not token or not project_path:
        raise HTTPException(
            status_code=400,
            detail="Forneça a URL completa do commit GitLab (ex: https://gitlab.empresa.com/grupo/projeto/-/commit/abc123) ou selecione uma conta GitLab cadastrada",
        )

    # Verifica se já existe
    existing = db.query(models.Commit).filter_by(id=commit_hash).first()
    if not existing:
        # Tenta match por SHA curto (8 chars)
        short = commit_hash[:8]
        existing = (
            db.query(models.Commit).filter(models.Commit.id.like(f"{short}%")).first()
        )
    if existing:
        return {"id": existing.id, "ja_existia": True}

    try:
        meta = obter_metadados_commit(gitlab_url, token, project_path, commit_hash)
        diff_text = obter_diff_commit(gitlab_url, token, project_path, commit_hash)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    sha_full = meta.get("id") or commit_hash
    committed_date_str = meta.get("committed_date") or meta.get("created_at") or ""
    data_formatada = datetime.now().strftime("%d/%m/%Y")
    if committed_date_str:
        try:
            clean = re.sub(r"(\.\d+)?([+-]\d{2}:?\d{2}|Z)$", "", committed_date_str)
            dt = datetime.strptime(clean, "%Y-%m-%dT%H:%M:%S")
            data_formatada = dt.strftime("%d/%m/%Y")
        except Exception:
            pass

    mensagem = meta.get("message", meta.get("title", ""))
    # Adiciona cabeçalho de metadados ao diff (mantém compatibilidade com evidence_generator)
    diff_com_header = "\n".join(
        [
            f"Data do commit: {data_formatada} | Diff do commit {sha_full[:8]}",
            f"commit {sha_full}",
            f"Author: {meta.get('author_name', '')} <{meta.get('author_email', '')}>",
            f"Date: {committed_date_str}",
            f"Project: {project_path}",
            f"Subject: {meta.get('title', '')}",
            "",
            mensagem,
            "",
            "--- DIFF COMEÇA AQUI ---",
            "",
            diff_text,
        ]
    )

    commit_obj = models.Commit(
        id=sha_full,
        data=data_formatada,
        projeto=project_path,
        autor=meta.get("author_name", ""),
        mensagem=mensagem,
        diff_raw=diff_com_header,
        importado_em=datetime.now().isoformat(),
    )
    db.add(commit_obj)
    db.commit()
    return {"id": sha_full, "ja_existia": False}


@app.get("/commits/{sha}")
def obter_commit(sha: str, db: Session = Depends(get_db)):
    """Retrieve a single commit by full or short SHA prefix.

    Returns:
        A JSON object with ``id``, ``data``, ``projeto``, ``autor``,
        ``mensagem``, ``diff_raw``, ``importado_em``, and activities billing metrics.

    Raises:
        HTTPException: 404 when no commit matches the given SHA prefix.
    """
    commit = db.query(models.Commit).filter(models.Commit.id.like(f"{sha}%")).first()
    if not commit:
        raise HTTPException(status_code=404, detail="Commit não encontrado")

    analise = db.query(models.Analise).filter_by(commit_id=commit.id).first()
    atividades_total = 0
    atividades_enviadas = 0
    hpa_total = 0.0
    hpa_enviado = 0.0
    if analise:
        try:
            atividades = json.loads(analise.atividades_json)
            atividades_total = len(atividades)
            hpa_total = sum(float(a.get("hpa", 0) or 0) for a in atividades)

            historicos = db.query(models.Historico).filter_by(commit_id=commit.id).all()
            envios_por_titulo = {}
            for h in historicos:
                envios_por_titulo[h.titulo] = envios_por_titulo.get(h.titulo, 0) + 1

            for a in atividades:
                titulo = a.get("titulo", "")
                hpa = float(a.get("hpa", 0) or 0)
                if envios_por_titulo.get(titulo, 0) > 0:
                    atividades_enviadas += 1
                    hpa_enviado += hpa
                    envios_por_titulo[titulo] -= 1
        except Exception:
            pass

    data_autor = None
    if commit.diff_raw:
        match_data = re.search(r"^Date:\s*(.+)$", commit.diff_raw, re.MULTILINE)
        if match_data:
            data_autor = match_data.group(1).strip()
    if not data_autor:
        data_autor = commit.importado_em

    return {
        "id": commit.id,
        "data": commit.data,
        "projeto": commit.projeto,
        "autor": commit.autor,
        "mensagem": commit.mensagem,
        "diff_raw": commit.diff_raw,
        "importado_em": commit.importado_em,
        "data_autor": data_autor,
        "analisado": analise is not None,
        "atividades_total": atividades_total,
        "atividades_enviadas": atividades_enviadas,
        "hpa_total": hpa_total,
        "hpa_enviado": hpa_enviado,
    }


@app.get("/commits/{sha}/check-data-fim")
def verificar_data_fim_commit(sha: str, db: Session = Depends(get_db)):
    """Verifica se cada atividade de um commit possui a data_fim gravada no portal/histórico."""
    commit = db.query(models.Commit).filter(models.Commit.id.like(f"{sha}%")).first()
    if not commit:
        raise HTTPException(status_code=404, detail="Commit não encontrado")

    analise = db.query(models.Analise).filter_by(commit_id=commit.id).first()
    if not analise:
        return {"commit_id": commit.id, "atividades": []}

    try:
        atividades = json.loads(analise.atividades_json)
    except Exception:
        atividades = []

    historicos = db.query(models.Historico).filter_by(commit_id=commit.id).all()
    historicos_por_titulo = {h.titulo: h for h in historicos}

    res_atividades = []
    db_changed = False

    for atv in atividades:
        titulo = atv.get("titulo", "")
        hist = historicos_por_titulo.get(titulo)
        atv_enviado = bool(atv.get("enviado"))

        if hist:
            enviado = True
            status_str = str(hist.status or "")
            if status_str not in ("Sem Data Fim", "Incompleta") and getattr(hist, "tem_data_fim", None) is False:
                hist.tem_data_fim = True
                db_changed = True

            if getattr(hist, "tem_data_fim", None) is False or "Sem Data Fim" in status_str or "Incompleta" in status_str:
                has_data_fim = False
            else:
                has_data_fim = True
        else:
            enviado = atv_enviado
            if enviado:
                hist = models.Historico(
                    commit_id=commit.id,
                    titulo=titulo,
                    codigo=atv.get("codigo_id", ""),
                    hpa=float(atv.get("hpa", 0)),
                    status="Enviado ao Munka",
                    enviado_em=datetime.now().isoformat(),
                    tem_data_fim=True,
                )
                db.add(hist)
                historicos_por_titulo[titulo] = hist
                db_changed = True
                has_data_fim = True
            else:
                has_data_fim = False

        res_atividades.append({
            "titulo": titulo,
            "codigo_id": atv.get("codigo_id", ""),
            "enviado": enviado,
            "has_data_fim": has_data_fim,
            "data_fim_missing": enviado and not has_data_fim
        })

    if db_changed:
        try:
            db.commit()
        except Exception:
            db.rollback()

    return {
        "commit_id": commit.id,
        "atividades": res_atividades
    }


@app.patch("/commits/{sha}")
def atualizar_commit(
    sha: str, req: AtualizarCommitRequest, db: Session = Depends(get_db)
):
    commit = db.query(models.Commit).filter(models.Commit.id.like(f"{sha}%")).first()
    if not commit:
        raise HTTPException(status_code=404, detail="Commit não encontrado")
    if req.data is not None:
        commit.data = req.data
    if req.projeto is not None:
        commit.projeto = req.projeto
    if req.autor is not None:
        commit.autor = req.autor
    if req.mensagem is not None:
        commit.mensagem = req.mensagem
    db.commit()
    return {"ok": True}


@app.delete("/commits/{sha}", status_code=204)
def deletar_commit(sha: str, db: Session = Depends(get_db)):
    """Delete a commit and its associated analysis by SHA prefix.

    Cascades the deletion to the related Analise record before removing the
    commit itself.

    Raises:
        HTTPException: 404 when no commit matches the given SHA prefix.
    """
    commit = db.query(models.Commit).filter(models.Commit.id.like(f"{sha}%")).first()
    if not commit:
        raise HTTPException(status_code=404, detail="Commit não encontrado")
    db.query(models.Analise).filter_by(commit_id=commit.id).delete()
    db.delete(commit)
    db.commit()


# ─── Endpoints: Análise ─────────────────────────────────────────────────────


@app.get("/commits/{sha}/analise")
def obter_analise(sha: str, db: Session = Depends(get_db)):
    """Retrieve the Gemini analysis for a commit.

    Returns:
        A JSON object with ``commit_id``, ``complexidade_global``,
        ``atividades`` (deserialized list with 'enviado' status), and ``analisado_em``.

    Raises:
        HTTPException: 404 when the commit or its analysis is not found.
    """
    commit = db.query(models.Commit).filter(models.Commit.id.like(f"{sha}%")).first()
    if not commit:
        raise HTTPException(status_code=404, detail="Commit não encontrado")
    analise = db.query(models.Analise).filter_by(commit_id=commit.id).first()
    if not analise:
        raise HTTPException(status_code=404, detail="Análise não encontrada")

    atividades = json.loads(analise.atividades_json)
    atividades = _injetar_status_envio(commit.id, atividades, db)

    return {
        "commit_id": analise.commit_id,
        "complexidade_global": analise.complexidade_global,
        "atividades": atividades,
        "analisado_em": analise.analisado_em,
        "codigos_com_imagem": sorted(evidencia_imagem.CODIGOS_COM_IMAGEM),
    }


def _carregar_atividade(sha: str, idx: int, db: Session):
    commit = db.query(models.Commit).filter(models.Commit.id.like(f"{sha}%")).first()
    if not commit:
        raise HTTPException(status_code=404, detail="Commit não encontrado")
    analise = db.query(models.Analise).filter_by(commit_id=commit.id).first()
    if not analise:
        raise HTTPException(status_code=404, detail="Análise não encontrada")
    atividades = json.loads(analise.atividades_json)
    if idx < 0 or idx >= len(atividades):
        raise HTTPException(status_code=400, detail="Índice de atividade inválido")
    return analise, atividades


def _exigir_imagem(atividade: dict):
    msg = evidencia_imagem.pendencia(atividade)
    if msg:
        raise HTTPException(status_code=400, detail=msg)


@app.post("/commits/{sha}/atividades/{idx}/imagem")
def anexar_imagem_atividade(sha: str, idx: int, req: ImagemAtividadeRequest, db: Session = Depends(get_db)):
    """Guarda temporariamente o print da tela da atividade até o envio ao Munka."""
    analise, atividades = _carregar_atividade(sha, idx, db)
    try:
        info = evidencia_imagem.salvar(req.data_base64)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    anterior = atividades[idx].get("imagem_evidencia") or {}
    evidencia_imagem.apagar(anterior.get("arquivo"))
    info["nome_original"] = (req.nome_original or "print")[:120]
    info["anexada_em"] = datetime.now().isoformat()
    atividades[idx]["imagem_evidencia"] = info
    analise.atividades_json = json.dumps(atividades, ensure_ascii=False)
    db.commit()
    return {"ok": True, "imagem_evidencia": info}


@app.delete("/commits/{sha}/atividades/{idx}/imagem")
def remover_imagem_atividade(sha: str, idx: int, db: Session = Depends(get_db)):
    analise, atividades = _carregar_atividade(sha, idx, db)
    evidencia_imagem.apagar((atividades[idx].get("imagem_evidencia") or {}).get("arquivo"))
    atividades[idx].pop("imagem_evidencia", None)
    analise.atividades_json = json.dumps(atividades, ensure_ascii=False)
    db.commit()
    return {"ok": True}


@app.get("/commits/{sha}/atividades/{idx}/imagem")
def obter_imagem_atividade(sha: str, idx: int, db: Session = Depends(get_db)):
    _, atividades = _carregar_atividade(sha, idx, db)
    nome = (atividades[idx].get("imagem_evidencia") or {}).get("arquivo")
    caminho = evidencia_imagem.caminho(nome)
    if not caminho:
        raise HTTPException(status_code=404, detail="Imagem não encontrada")
    return FileResponse(caminho, media_type=evidencia_imagem.mime(nome))


@app.post("/commits/{sha}/analisar")
def analisar_commit(sha: str, req: AnalisarRequest, db: Session = Depends(get_db)):
    """Queue (or return cached) Gemini analysis for a commit diff.

    If a cached analysis exists and ``req.forcar`` is ``False``, returns the
    result immediately. Otherwise queues an async Celery task and returns
    ``{"task_id": ..., "status": "queued"}`` for the client to poll via
    ``GET /task/{task_id}``.

    Raises:
        HTTPException: 404 when the commit is not found.
    """
    commit = db.query(models.Commit).filter(models.Commit.id.like(f"{sha}%")).first()
    if not commit:
        raise HTTPException(status_code=404, detail="Commit não encontrado")

    analise_existente = db.query(models.Analise).filter_by(commit_id=commit.id).first()
    if analise_existente and not req.forcar:
        atividades = json.loads(analise_existente.atividades_json)
        atividades = _injetar_status_envio(commit.id, atividades, db)
        return {
            "commit_id": analise_existente.commit_id,
            "complexidade_global": analise_existente.complexidade_global,
            "atividades": atividades,
            "analisado_em": analise_existente.analisado_em,
        }

    task = analisar_commit_task.delay(commit.id, commit.diff_raw, req.forcar)
    return {"task_id": task.id, "status": "queued"}


@app.get("/task/{task_id}")
def get_task_status(task_id: str):
    """Return the current state of a Celery background task.

    Returns a JSON object with ``task_id``, ``status`` (PENDING / STARTED /
    PROGRESS / SUCCESS / FAILURE), ``result`` (on SUCCESS), and ``error``
    (on FAILURE).
    """
    result = AsyncResult(task_id, app=celery_app)
    payload: dict = {"task_id": task_id, "status": result.state}
    if result.state == "SUCCESS":
        payload["result"] = result.result
    elif result.state == "FAILURE":
        payload["error"] = str(result.result)
    elif result.state == "PROGRESS":
        payload["meta"] = result.info or {}
    return payload


@app.put("/commits/{sha}/atividades")
def atualizar_atividades(
    sha: str, req: AtualizarAtividadesRequest, db: Session = Depends(get_db)
):
    """Overwrite the activity list (and optionally global complexity) of an existing analysis.

    Replaces the stored ``atividades_json`` with the provided list.
    Optionally updates ``complexidade_global`` when the field is included in
    the request body.

    Returns:
        ``{"ok": true}`` on success.

    Raises:
        HTTPException: 404 when the commit or its analysis is not found.
    """
    commit = db.query(models.Commit).filter(models.Commit.id.like(f"{sha}%")).first()
    if not commit:
        raise HTTPException(status_code=404, detail="Commit não encontrado")
    analise = db.query(models.Analise).filter_by(commit_id=commit.id).first()
    if not analise:
        raise HTTPException(
            status_code=404,
            detail="Análise não encontrada. Execute /analisar primeiro.",
        )

    # imagem_evidencia só muda pelos endpoints de imagem e pelo worker de envio:
    # o valor gravado prevalece sobre o que vier da tela (que pode estar desatualizado).
    try:
        atuais = json.loads(analise.atividades_json or "[]")
    except Exception:
        atuais = []
    for i, atv in enumerate(req.atividades):
        if not isinstance(atv, dict):
            continue
        gravada = atuais[i].get("imagem_evidencia") if i < len(atuais) and isinstance(atuais[i], dict) else None
        if gravada:
            atv["imagem_evidencia"] = gravada
        else:
            atv.pop("imagem_evidencia", None)

    analise.atividades_json = json.dumps(req.atividades, ensure_ascii=False)
    if req.complexidade_global is not None:
        analise.complexidade_global = req.complexidade_global
    db.commit()
    return {"ok": True}


@app.post("/commits/{sha}/preview-evidencia")
def preview_evidencia(sha: str, req: PreviewEvidenciaRequest, db: Session = Depends(get_db)):
    """Generate a preview of the HTML evidence for a given activity.
    """
    commit = db.query(models.Commit).filter(models.Commit.id.like(f"{sha}%")).first()
    if not commit:
        raise HTTPException(status_code=404, detail="Commit não encontrado")
    
    atividade = req.atividade
    complexidade = atividade.get("complexidade")
    if complexidade:
        complexity = complexidade
    else:
        is_media = str(atividade.get("codigo_id", "")).startswith(("57", "58", "59", "60", "61"))
        complexity = "Média" if is_media else "Baixa/Única"
        
    cfg = obter_config_valores()
    hora_inicio = cfg.get("MUNKA_DATA_INICIO", "08:00")
    data_inicio_val = hora_inicio if " " in hora_inicio else f"{commit.data} {hora_inicio}"

    commit_metadata = {
        "sha": commit.id,
        "data_inicio": data_inicio_val,
    }
    
    system_name = req.projeto or commit.projeto or "Novo Sistema"
    
    try:
        evidencia_html = gerar_html_evidencia(
            atividade,
            commit_metadata,
            commit.diff_raw,
            system_name=system_name,
            complexity=complexity,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao gerar evidência: {str(e)}")

    caminho_print = evidencia_imagem.caminho_da_atividade(atividade)
    if caminho_print:
        evidencia_html += evidencia_imagem.secao_html(caminho_print)

    return {"html": evidencia_html}


# ─── Endpoints: Envio ao Munka ──────────────────────────────────────────────


@app.post("/commits/{sha}/enviar")
def enviar_atividade(sha: str, req: EnviarRequest, db: Session = Depends(get_db)):
    """Submit a single activity from a commit's analysis to the Munka system.

    Generates a PNG diff image and HTML evidence snippet, then drives the
    Munka web UI via Playwright (``MunkaAutomation``) to create and
    homologate the activity.  If Munka detects a duplicate, the submission
    is skipped and flagged without raising an error.  A successful
    submission is recorded in the ``Historico`` table.

    Returns:
        A JSON object with ``ok`` (``true``), ``pulada_duplicada`` (boolean),
        and ``mensagem`` describing the outcome.

    Raises:
        HTTPException: 400 when the commit/analysis is missing, the activity
            index is out of range, or Munka credentials are not configured.
        HTTPException: 500 when diff image generation or Playwright
            automation fails.
    """
    commit = db.query(models.Commit).filter(models.Commit.id.like(f"{sha}%")).first()
    if not commit:
        raise HTTPException(status_code=404, detail="Commit não encontrado")
    analise = db.query(models.Analise).filter_by(commit_id=commit.id).first()
    if not analise:
        raise HTTPException(status_code=404, detail="Análise não encontrada")

    atividades = json.loads(analise.atividades_json)
    if req.atividade_idx < 0 or req.atividade_idx >= len(atividades):
        raise HTTPException(status_code=400, detail="Índice de atividade inválido")

    atividade = atividades[req.atividade_idx]
    _exigir_imagem(atividade)

    cfg = obter_config_valores()
    user = cfg.get("MUNKA_USER")
    password = cfg.get("MUNKA_PASS")
    if not user or not password:
        raise HTTPException(
            status_code=400, detail="Credenciais MUNKA_USER/MUNKA_PASS não configuradas"
        )

    # Print da tela (quando anexado): vai embutido na evidência e no campo de anexo do Munka
    image_path = evidencia_imagem.caminho_da_atividade(atividade)

    gitlab_base = req.gitlab_url or cfg.get("GITLAB_URL", "")
    if gitlab_base:
        # Monta URL completa: base + caminho do projeto + /commit/SHA
        gitlab_url_commit = f"{gitlab_base.rstrip('/')}/{(commit.projeto or '').strip('/')}/commit/{commit.id}"
    else:
        gitlab_url_commit = commit.id

    hora_inicio = cfg.get("MUNKA_DATA_INICIO", "08:00")
    hora_fim = cfg.get("MUNKA_DATA_FIM", "18:00")
    data_inicio_val = hora_inicio if " " in hora_inicio else f"{commit.data} {hora_inicio}"
    data_fim_val = hora_fim if " " in hora_fim else f"{commit.data} {hora_fim}"

    commit_metadata = {
        "data_inicio": data_inicio_val,
        "data_fim": data_fim_val,
        "sha": commit.id,
        "url": gitlab_url_commit,
    }
    dev_profile = {
        "cargo": req.cargo,
        "nivel": req.nivel,
        "responsavel": req.responsavel,
        "status_id": req.status_id,
    }

    complexidade = atividade.get("complexidade")
    if complexidade:
        atividade["is_media"] = (complexidade in ("Média", "Alta"))
    else:
        prefixes_media = ("57", "58", "59", "60", "61")
        atividade["is_media"] = str(atividade.get("codigo_id", "")).startswith(
            prefixes_media
        )

    # Gera evidência HTML se não existir na atividade
    evidencia_html = atividade.get("evidencia_html")
    if not evidencia_html:
        if complexidade:
            complexity = complexidade
        else:
            complexity = "Média" if atividade.get("is_media") else "Baixa/Única"
        try:
            evidencia_html = gerar_html_evidencia(
                atividade,
                commit_metadata,
                commit.diff_raw,
                system_name=req.projeto,
                complexity=complexity,
            )
        except Exception:
            evidencia_html = ""

    if image_path:
        evidencia_html = (evidencia_html or "") + evidencia_imagem.secao_html(image_path)

    try:
        auto = MunkaAutomation(
            username=user,
            password=password,
            munka_url=cfg.get("MUNKA_URL", ""),
            headless=True,
        )
        resultado, task_id = auto.cadastrar_e_homologar_completo(
            task_data=atividade,
            image_path=image_path,
            product_name=req.produto,
            project_name=req.projeto,
            dev_profile=dev_profile,
            commit_metadata=commit_metadata,
            custom_evidence_html=evidencia_html,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro no Playwright: {e}")

    pulada = resultado == "PULADA_DUPLICADA"
    if image_path and not pulada:
        evidencia_imagem.marcar_enviada(atividade)
        analise.atividades_json = json.dumps(atividades, ensure_ascii=False)
    status_map = STATUS_MAP
    if pulada:
        hist_status = "Concluído"
        tem_df = True
    else:
        hist_status = status_map.get(req.status_id, "Enviado ao Munka")
        tem_df = True
        if "Sem Data Fim" in str(hist_status) or "Incompleta" in str(hist_status):
            tem_df = False

    hist = (
        db.query(models.Historico)
        .filter_by(commit_id=commit.id, titulo=atividade.get("titulo", ""))
        .first()
    )

    if hist:
        hist.status = hist_status
        hist.tem_data_fim = tem_df
        hist.enviado_em = datetime.now().isoformat()
        if atividade.get("codigo_id"):
            hist.codigo = atividade.get("codigo_id")
        if atividade.get("hpa"):
            hist.hpa = float(atividade.get("hpa"))
    else:
        hist = models.Historico(
            commit_id=commit.id,
            titulo=atividade.get("titulo", ""),
            codigo=atividade.get("codigo_id", ""),
            hpa=float(atividade.get("hpa", 0)),
            status=hist_status,
            enviado_em=datetime.now().isoformat(),
            tem_data_fim=tem_df,
        )
        db.add(hist)

    try:
        atvs = json.loads(analise.atividades_json)
        for a in atvs:
            if a.get("titulo") == atividade.get("titulo"):
                a["enviado"] = True
        analise.atividades_json = json.dumps(atvs, ensure_ascii=False)
    except Exception:
        pass

    db.commit()

    task_url = None
    if task_id:
        munka_url = cfg.get("MUNKA_URL", "").rstrip("/")
        if munka_url:
            task_url = f"{munka_url}/tarefamodelview/show/{task_id}"

    return {
        "ok": True,
        "pulada_duplicada": pulada,
        "task_url": task_url,
        "mensagem": "Pulada: já cadastrada"
        if pulada
        else "Enviado e Homologado com sucesso!",
    }


@app.get("/commits/{sha}/enviar-stream")
def enviar_atividade_stream(
    sha: str, atividade_idx: int, headless: bool = True, db: Session = Depends(get_db)
):
    import time
    from fastapi.responses import StreamingResponse

    commit = db.query(models.Commit).filter(models.Commit.id.like(f"{sha}%")).first()
    if not commit:
        raise HTTPException(status_code=404, detail="Commit não encontrado")
    analise = db.query(models.Analise).filter_by(commit_id=commit.id).first()
    if not analise:
        raise HTTPException(status_code=404, detail="Análise não encontrada")

    atividades = json.loads(analise.atividades_json)
    if atividade_idx < 0 or atividade_idx >= len(atividades):
        raise HTTPException(status_code=400, detail="Índice de atividade inválido")

    cfg = obter_config_valores()
    if not cfg.get("MUNKA_USER") or not cfg.get("MUNKA_PASS"):
        raise HTTPException(
            status_code=400, detail="Credenciais MUNKA_USER/MUNKA_PASS não configuradas"
        )

    task = enviar_atividade_task.delay(commit.id, atividade_idx, cfg)
    task_id = task.id

    def sse_generator():
        last_log_idx = 0
        while True:
            result = AsyncResult(task_id, app=celery_app)
            state = result.state
            meta = result.info if isinstance(result.info, dict) else {}

            logs = meta.get("logs", [])
            for log in logs[last_log_idx:]:
                last_log_idx += 1
                yield f"event: log\ndata: {json.dumps({'message': log}, ensure_ascii=False)}\n\n"

            if state == "SUCCESS":
                res = result.result or {}
                resultado = res.get("resultado", "ENVIADO")
                remaining = (res.get("logs") or [])[last_log_idx:]
                for log in remaining:
                    yield f"event: log\ndata: {json.dumps({'message': log}, ensure_ascii=False)}\n\n"
                yield f"event: success\ndata: {json.dumps({'message': resultado}, ensure_ascii=False)}\n\n"
                break
            elif state == "FAILURE":
                yield f"event: error\ndata: {json.dumps({'message': str(result.result)}, ensure_ascii=False)}\n\n"
                break

            time.sleep(0.5)
            yield ": keep-alive\n\n"

    return StreamingResponse(sse_generator(), media_type="text/event-stream")


# ─── Endpoints: Histórico ────────────────────────────────────────────────────


@app.get("/historico")
def listar_historico(db: Session = Depends(get_db)):
    """List all successfully submitted activities ordered by most-recently sent first.

    Returns:
        A JSON array where each element contains ``id``, ``commit_id``,
        ``titulo``, ``codigo``, ``hpa``, ``status``, ``enviado_em``, and joined
        commit details if available.
    """
    itens = (
        db.query(models.Historico, models.Commit)
        .outerjoin(models.Commit, models.Historico.commit_id == models.Commit.id)
        .order_by(models.Historico.enviado_em.desc())
        .all()
    )
    res = []
    for h, c in itens:
        commit_data_autor = None
        if c:
            if c.diff_raw:
                match_data = re.search(r"^Date:\s*(.+)$", c.diff_raw, re.MULTILINE)
                if match_data:
                    commit_data_autor = match_data.group(1).strip()
            if not commit_data_autor:
                commit_data_autor = c.importado_em

        res.append({
            "id": h.id,
            "commit_id": h.commit_id,
            "titulo": h.titulo,
            "codigo": h.codigo,
            "hpa": h.hpa,
            "status": h.status,
            "status_munka": getattr(h, "status_munka", None),
            "munka_atualizado_em": getattr(h, "munka_atualizado_em", None),
            "task_id": getattr(h, "task_id", None),
            "task_url": getattr(h, "task_url", None),
            "tem_data_fim": h.tem_data_fim if getattr(h, "tem_data_fim", None) is not None else True,
            "enviado_em": h.enviado_em,
            "commit_data": c.data if c else None,
            "commit_data_autor": commit_data_autor,
            "commit_autor": c.autor if c else None,
            "commit_mensagem": c.mensagem if c else None,
        })
    return res



@app.delete("/historico/{item_id}", status_code=204)
def deletar_historico_item(item_id: int, db: Session = Depends(get_db)):
    """Delete a history record by ID."""
    item = db.query(models.Historico).filter_by(id=item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item do histórico não encontrado")
    db.delete(item)
    db.commit()


# ─── Endpoints: Tarefas do Mês / Ajuste Munka ───────────────────────────────


def _task_id_do_envio_da_atividade(db: Session, commit_id: str, titulo: str) -> Optional[str]:
    """Retorna o task_id do Munka da atividade exata (commit + título), via job de envio concluído.

    Cada atividade de um commit gera uma tarefa própria no Munka; casar só por commit
    atribuiria o mesmo ID a todas as atividades.
    """
    analise = db.query(models.Analise).filter_by(commit_id=commit_id).first()
    if not analise or not analise.atividades_json or not titulo:
        return None
    try:
        atividades = json.loads(analise.atividades_json)
    except Exception:
        return None
    indices = [i for i, a in enumerate(atividades) if (a.get("titulo") or "").strip() == titulo.strip()]
    if not indices:
        return None
    jobs = (
        db.query(models.Fila)
        .filter(
            models.Fila.commit_id == commit_id,
            models.Fila.tipo == "envio",
            models.Fila.status == "done",
            models.Fila.atividade_idx.in_(indices),
        )
        .order_by(models.Fila.id.desc())
        .all()
    )
    for j in jobs:
        try:
            t_id = (json.loads(j.resultado or "{}") or {}).get("task_id")
        except Exception:
            t_id = None
        if t_id:
            return str(t_id)
    return None


@app.get("/tarefas-mes")
def listar_tarefas_mes(
    mes: Optional[int] = None,
    ano: Optional[int] = None,
    db: Session = Depends(get_db),
):
    """Retorna as tarefas lançadas no mês/ano indicado (padrão: mês atual).
    Calcula se cada tarefa pode ser alterada (ou seja, NÃO está na aba de concluído pelo supervisor).
    """
    now = datetime.now()
    alvo_mes = mes if mes is not None else now.month
    alvo_ano = ano if ano is not None else now.year

    prefixo_iso = f"{alvo_ano:04d}-{alvo_mes:02d}"
    padrao_br = f"/{alvo_mes:02d}/{alvo_ano:04d}"

    itens = (
        db.query(models.Historico, models.Commit)
        .outerjoin(models.Commit, models.Historico.commit_id == models.Commit.id)
        .order_by(models.Historico.enviado_em.desc())
        .all()
    )

    tarefas = []
    total = 0
    editaveis = 0
    concluidas = 0

    cfg = obter_config_valores()
    munka_base = cfg.get("MUNKA_URL", "").rstrip("/")

    for h, c in itens:
        pertence_ao_mes = False
        if h.enviado_em and h.enviado_em.startswith(prefixo_iso):
            pertence_ao_mes = True
        elif c and c.data and (padrao_br in c.data or c.data.endswith(f"{alvo_mes:02d}/{alvo_ano:04d}")):
            pertence_ao_mes = True

        if not pertence_ao_mes:
            continue

        total += 1

        # Verifica se tem task_id
        task_id = getattr(h, "task_id", None)
        task_url = getattr(h, "task_url", None)
        if not task_id:
            f_job = (
                db.query(models.Fila)
                .filter(
                    models.Fila.commit_id == h.commit_id,
                    models.Fila.tipo == "envio",
                    models.Fila.status == "done",
                )
                .first()
            )
            if f_job and f_job.resultado:
                try:
                    res_json = json.loads(f_job.resultado)
                    if isinstance(res_json, dict):
                        t_id = res_json.get("task_id")
                        if t_id:
                            task_id = str(t_id)
                            h.task_id = task_id
                            if not task_url and munka_base:
                                task_url = f"{munka_base}/tarefamodelview/show/{task_id}"
                                h.task_url = task_url
                            db.commit()
                except Exception:
                    pass
            # Vínculo preciso por atividade: título do histórico == título da atividade (atividade_idx) do envio.
            task_id_encontrado = _task_id_do_envio_da_atividade(db, h.commit_id, h.titulo)
            if task_id_encontrado:
                task_id = task_id_encontrado
                h.task_id = task_id
                if not task_url and munka_base:
                    task_url = f"{munka_base}/tarefamodelview/show/{task_id}"
                    h.task_url = task_url
                db.commit()

        if not task_url and task_id and munka_base:
            task_url = f"{munka_base}/tarefamodelview/show/{task_id}"

        status_str = (h.status_munka or h.status or "").strip()
        is_concluida = eh_concluido(status_str)
        if is_concluida:
            concluidas += 1
        else:
            editaveis += 1

        # Todas as tarefas estão liberadas para seleção e alteração quantas vezes for necessário
        pode_alterar = True

        tarefas.append({
            "id": h.id,
            "commit_id": h.commit_id,
            "titulo": h.titulo,
            "codigo": h.codigo,
            "hpa": h.hpa,
            "status": h.status,
            "status_munka": getattr(h, "status_munka", None),
            "munka_atualizado_em": getattr(h, "munka_atualizado_em", None),
            "task_id": task_id,
            "task_url": task_url,
            "tem_data_fim": h.tem_data_fim if getattr(h, "tem_data_fim", None) is not None else True,
            "enviado_em": h.enviado_em,
            "commit_data": c.data if c else None,
            "commit_autor": c.autor if c else None,
            "commit_mensagem": c.mensagem if c else None,
            "pode_alterar": pode_alterar,
        })

    return {
        "mes": alvo_mes,
        "ano": alvo_ano,
        "total": total,
        "editaveis": total,  # Todas as tarefas lançadas estão disponíveis para ajuste livre
        "concluidas": concluidas,
        "tarefas": tarefas,
    }


@app.post("/tarefas-mes/sincronizar", status_code=201)
def sincronizar_status_munka(db: Session = Depends(get_db)):
    """Enfileira job no Celery para ler os status das tarefas no portal Munka."""
    from celery_tasks import sincronizar_status_munka_task

    info_sync = {
        "resultado": "PENDING",
        "logs": ["Job de sincronização registrado. Aguardando worker da fila..."],
    }
    job = models.Fila(
        tipo="verificacao",
        commit_id="",
        status="pending",
        resultado=json.dumps(info_sync, ensure_ascii=False),
        criado_em=datetime.now().isoformat(),
    )
    db.add(job)
    db.flush()

    task = sincronizar_status_munka_task.delay(job.id)
    job.task_id = task.id
    db.commit()

    return {"ok": True, "job_id": job.id, "message": "Sincronização com o portal Munka enfileirada com sucesso!"}


@app.post("/tarefas-mes/ajustar", status_code=201)
def ajustar_tarefas_munka(req: AjusteTarefasRequest, db: Session = Depends(get_db)):
    """Enfileira job no Celery para alterar campos de uma ou múltiplas tarefas lançadas no portal Munka."""
    if not req.historico_ids:
        raise HTTPException(status_code=400, detail="Nenhuma tarefa selecionada para ajuste.")

    alteracoes = {}
    if req.cargo:
        alteracoes["cargo"] = req.cargo
    if req.nivel:
        alteracoes["nivel"] = req.nivel
    if req.responsavel:
        alteracoes["responsavel"] = req.responsavel
    if req.produto:
        alteracoes["produto"] = req.produto
    if req.tipo:
        alteracoes["tipo"] = req.tipo
    if req.projeto:
        alteracoes["projeto"] = req.projeto
    if req.status_id:
        alteracoes["status_id"] = req.status_id
    elif req.status:
        alteracoes["status"] = req.status

    if not alteracoes:
        raise HTTPException(status_code=400, detail="Nenhum campo fornecido para alteração.")

    tarefas_alvo = db.query(models.Historico).filter(models.Historico.id.in_(req.historico_ids)).all()
    if not tarefas_alvo:
        raise HTTPException(status_code=400, detail="Nenhuma tarefa encontrada para os IDs informados.")

    from celery_tasks import ajustar_tarefa_individual_task

    status_map = STATUS_MAP
    target_status_id = alteracoes.get("status_id") or alteracoes.get("status")
    target_status_nome = status_map.get(str(target_status_id)) if target_status_id else None

    # Se a alteração for apenas status, verifica quais já estão no status desejado
    apenas_status = len(alteracoes) == 1 and target_status_nome is not None

    jobs_criados = []
    tarefas_para_enfileirar = []
    ja_atualizadas = []

    for t in tarefas_alvo:
        # Se for apenas mudança de status e a tarefa já estiver no status desejado, pula
        if apenas_status:
            st = (t.status_munka or t.status or "").strip()
            if st.lower() == target_status_nome.lower():
                ja_atualizadas.append(t.id)
                continue
        tarefas_para_enfileirar.append(t)

    if not tarefas_para_enfileirar and ja_atualizadas:
        return {
            "ok": True,
            "job_id": None,
            "job_ids": [],
            "total_enfileiradas": 0,
            "total_ignoradas": len(ja_atualizadas),
            "message": f"Todas as {len(ja_atualizadas)} tarefa(s) já estavam no status '{target_status_nome}'."
        }

    for t in tarefas_para_enfileirar:
        info_inicial = {
            "resultado": "PENDING",
            "alteracoes": alteracoes,
            "tarefa_id": t.id,
            "titulo": t.titulo,
            "logs": [f"Tarefa #{t.id} ('{t.titulo[:40]}...') enfileirada para ajuste paralelo."],
        }
        job = models.Fila(
            tipo="ajuste",
            commit_id=t.commit_id or "",
            status="pending",
            resultado=json.dumps(info_inicial, ensure_ascii=False),
            criado_em=datetime.now().isoformat(),
        )
        db.add(job)
        db.flush()

        task = ajustar_tarefa_individual_task.delay(t.id, alteracoes, job.id)
        job.task_id = task.id
        jobs_criados.append(job.id)

    db.commit()

    msg = f"{len(jobs_criados)} tarefa(s) enfileirada(s) para ajuste concorrente em paralelo!"
    if ja_atualizadas:
        msg += f" ({len(ja_atualizadas)} já estavam atualizadas)."

    return {
        "ok": True,
        "job_id": jobs_criados[0] if jobs_criados else None,
        "job_ids": jobs_criados,
        "total_enfileiradas": len(jobs_criados),
        "total_ignoradas": len(ja_atualizadas),
        "message": msg,
    }


# ─── Endpoints: Projeto / Atualização do Git ────────────────────────────────

_git_cache = {"last_check": 0.0, "behind_count": 0, "has_update": False, "error": None}
GIT_CACHE_DURATION = 600  # 10 minutos


def obter_status_atualizacao_git() -> dict:
    now = time.time()
    if now - _git_cache["last_check"] < GIT_CACHE_DURATION:
        return {
            "has_update": _git_cache["has_update"],
            "behind_count": _git_cache["behind_count"],
            "cached": True,
            "error": _git_cache["error"],
        }

    backend_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(backend_dir)

    try:
        # Executa git fetch para atualizar as informações remotas (timeout de 8s)
        subprocess.run(
            ["git", "fetch"], cwd=repo_root, capture_output=True, check=True, timeout=8
        )

        # Tenta contar a diferença de commits em relação ao upstream
        try:
            res = subprocess.run(
                ["git", "rev-list", "--count", "HEAD..@{u}"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=True,
                timeout=4,
            )
            count = int(res.stdout.strip())
            _git_cache["behind_count"] = count
            _git_cache["has_update"] = count > 0
            _git_cache["error"] = None
        except subprocess.CalledProcessError:
            # Fallback se não houver upstream configurado: tenta origin/main
            try:
                res_main = subprocess.run(
                    ["git", "rev-list", "--count", "HEAD..origin/main"],
                    cwd=repo_root,
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=4,
                )
                count = int(res_main.stdout.strip())
                _git_cache["behind_count"] = count
                _git_cache["has_update"] = count > 0
                _git_cache["error"] = None
            except Exception as e_inner:
                _git_cache["error"] = str(e_inner)
                _git_cache["behind_count"] = 0
                _git_cache["has_update"] = False
    except Exception as e:
        _git_cache["error"] = str(e)
        # Não altera os valores de has_update e behind_count anteriores para evitar oscilações abruptas se a rede falhar

    _git_cache["last_check"] = now
    return {
        "has_update": _git_cache["has_update"],
        "behind_count": _git_cache["behind_count"],
        "cached": False,
        "error": _git_cache["error"],
    }


@app.get("/projeto/atualizacao")
def verificar_atualizacao_projeto():
    """Verifica se há atualizações pendentes no repositório remoto Git do projeto."""
    return obter_status_atualizacao_git()


# ─── Endpoints: Configuração ────────────────────────────────────────────────


@app.get("/status-munka")
def listar_status_munka():
    """Catálogo único de status do Munka (colunas do Kanban, filtros e selects)."""
    return listar_catalogo()


@app.get("/config")
def obter_config():
    """Return the current application configuration with sensitive values masked.

    API keys and passwords are replaced with ``"***"`` when set, or an
    empty string when absent.  A ``status`` sub-object provides boolean
    flags indicating whether each service is fully configured.

    Returns:
        A JSON object with config values.
    """
    cfg = obter_config_valores()
    concurrency_cfg = get_concurrency_config()
    return {
        "gemini_api_key": "***" if cfg.get("GEMINI_API_KEY") else "",
        "munka_url": cfg.get("MUNKA_URL", ""),
        "munka_user": cfg.get("MUNKA_USER", ""),
        "munka_pass": "***" if cfg.get("MUNKA_PASS") else "",
        "gitlab_token": "***" if cfg.get("GITLAB_TOKEN") else "",
        "gitlab_url": cfg.get("GITLAB_URL", ""),
        "munka_cargo": cfg.get("MUNKA_CARGO", "9"),
        "munka_nivel": cfg.get("MUNKA_NIVEL", "3"),
        "munka_responsavel": cfg.get("MUNKA_RESPONSAVEL", ""),
        "munka_produto": cfg.get("MUNKA_PRODUTO", "[DESENV] MUNKA"),
        "munka_projeto": cfg.get("MUNKA_PROJETO", "MUNKA Multicontrato"),
        "munka_status_id": cfg.get("MUNKA_STATUS_ID", "17"),
        "munka_data_inicio": cfg.get("MUNKA_DATA_INICIO", "08:00"),
        "munka_data_fim": cfg.get("MUNKA_DATA_FIM", "18:00"),
        "status": {
            "gemini": bool(cfg.get("GEMINI_API_KEY")),
            "munka": bool(cfg.get("MUNKA_USER") and cfg.get("MUNKA_PASS")),
            "gitlab": bool(cfg.get("GITLAB_TOKEN")),
        },
        "concurrency": {
            "cpu_cores": concurrency_cfg["cpu_cores"],
            "total_system_limit": concurrency_cfg["total"],
            "limit_per_queue": concurrency_cfg["queues"]["analises"],
            "dynamic_sharing": concurrency_cfg.get("dynamic_sharing", True),
            "queues": concurrency_cfg["queues"],
        },
    }


@app.post("/config")
def salvar_config(req: ConfiguracaoRequest):
    """Save application configuration values to the .env file and current process environment.

    Only fields that are explicitly provided (non-``None``, non-empty string)
    are written.  Omitted fields are left unchanged.

    Returns:
        ``{"ok": true}`` on success.
    """
    mapping = {
        "gemini_api_key": "GEMINI_API_KEY",
        "munka_url": "MUNKA_URL",
        "munka_user": "MUNKA_USER",
        "munka_pass": "MUNKA_PASS",
        "gitlab_token": "GITLAB_TOKEN",
        "gitlab_url": "GITLAB_URL",
        "munka_cargo": "MUNKA_CARGO",
        "munka_nivel": "MUNKA_NIVEL",
        "munka_responsavel": "MUNKA_RESPONSAVEL",
        "munka_produto": "MUNKA_PRODUTO",
        "munka_projeto": "MUNKA_PROJETO",
        "munka_status_id": "MUNKA_STATUS_ID",
        "munka_data_inicio": "MUNKA_DATA_INICIO",
        "munka_data_fim": "MUNKA_DATA_FIM",
    }
    for field, env_key in mapping.items():
        value = getattr(req, field)
        if value is not None:
            if field in ("gemini_api_key", "munka_pass", "gitlab_token"):
                if value != "" and value != "***":
                    _update_env(env_key, value)
            else:
                _update_env(env_key, value)
    return {"ok": True}


# ─── Endpoints: Contas GitLab ─────────────────────────────────────────────


def _mascarar_token(tok: str) -> str:
    if not tok:
        return ""
    if len(tok) <= 8:
        return "***"
    return f"{tok[:4]}...{tok[-4:]}"


@app.get("/git-accounts", response_model=list[GitAccountResponse])
def listar_git_accounts(db: Session = Depends(get_db)):
    """Lista todas as contas/instâncias do GitLab cadastradas no sistema."""
    contas = (
        db.query(models.GitAccount)
        .order_by(models.GitAccount.padrao.desc(), models.GitAccount.id.asc())
        .all()
    )
    return [
        GitAccountResponse(
            id=c.id,
            nome=c.nome,
            url=c.url,
            token_mascarado=_mascarar_token(c.token),
            padrao=bool(c.padrao),
            criado_em=c.criado_em,
        )
        for c in contas
    ]


@app.post("/git-accounts", status_code=201, response_model=GitAccountResponse)
def criar_git_account(req: GitAccountCreate, db: Session = Depends(get_db)):
    """Cadastra uma nova conta/instância do GitLab."""
    url = req.url.strip().rstrip("/")
    if not url:
        raise HTTPException(status_code=400, detail="URL do GitLab é obrigatória")
    if not req.token.strip():
        raise HTTPException(status_code=400, detail="Token do GitLab é obrigatório")

    nome = req.nome.strip() or url

    # Se for marcado como padrão, desmarca os demais
    if req.padrao:
        db.query(models.GitAccount).update({"padrao": False})

    # Se for a primeira conta cadastrada, define como padrão automaticamente
    primeira = db.query(models.GitAccount).count() == 0
    padrao = req.padrao or primeira

    nova_conta = models.GitAccount(
        nome=nome,
        url=url,
        token=req.token.strip(),
        padrao=padrao,
        criado_em=datetime.now().isoformat(),
    )
    db.add(nova_conta)
    db.commit()
    db.refresh(nova_conta)

    return GitAccountResponse(
        id=nova_conta.id,
        nome=nova_conta.nome,
        url=nova_conta.url,
        token_mascarado=_mascarar_token(nova_conta.token),
        padrao=bool(nova_conta.padrao),
        criado_em=nova_conta.criado_em,
    )


@app.put("/git-accounts/{account_id}", response_model=GitAccountResponse)
def atualizar_git_account(
    account_id: int, req: GitAccountUpdate, db: Session = Depends(get_db)
):
    """Atualiza uma conta/instância do GitLab existente."""
    conta = db.query(models.GitAccount).filter_by(id=account_id).first()
    if not conta:
        raise HTTPException(status_code=404, detail="Conta GitLab não encontrada")

    if req.nome is not None and req.nome.strip():
        conta.nome = req.nome.strip()
    if req.url is not None and req.url.strip():
        conta.url = req.url.strip().rstrip("/")
    if req.token is not None and req.token.strip() and not req.token.startswith("***"):
        conta.token = req.token.strip()

    if req.padrao is True:
        db.query(models.GitAccount).filter(models.GitAccount.id != account_id).update(
            {"padrao": False}
        )
        conta.padrao = True
    elif req.padrao is False:
        conta.padrao = False

    db.commit()
    db.refresh(conta)

    return GitAccountResponse(
        id=conta.id,
        nome=conta.nome,
        url=conta.url,
        token_mascarado=_mascarar_token(conta.token),
        padrao=bool(conta.padrao),
        criado_em=conta.criado_em,
    )


@app.delete("/git-accounts/{account_id}", status_code=204)
def remover_git_account(account_id: int, db: Session = Depends(get_db)):
    """Remove uma conta/instância do GitLab cadastrada."""
    conta = db.query(models.GitAccount).filter_by(id=account_id).first()
    if not conta:
        raise HTTPException(status_code=404, detail="Conta GitLab não encontrada")

    era_padrao = conta.padrao
    db.delete(conta)
    db.commit()

    # Se removeu a padrão, define a primeira restante como padrão
    if era_padrao:
        restante = db.query(models.GitAccount).first()
        if restante:
            restante.padrao = True
            db.commit()

    return None


@app.post("/git-accounts/{account_id}/testar")
def testar_git_account(account_id: int, db: Session = Depends(get_db)):
    """Testa a conectividade e autenticação com o GitLab usando as credenciais cadastradas."""
    conta = db.query(models.GitAccount).filter_by(id=account_id).first()
    if not conta:
        raise HTTPException(status_code=404, detail="Conta GitLab não encontrada")

    try:
        resultado = testar_conexao_gitlab(conta.url, conta.token)
        return {
            "ok": True,
            "conta_id": conta.id,
            "nome_conta": conta.nome,
            "url": conta.url,
            "usuario": resultado.get("usuario"),
            "nome": resultado.get("nome"),
            "email": resultado.get("email"),
            "mensagem": f"Conexão com {conta.nome} estabelecida com sucesso! Usuário autenticado: {resultado.get('usuario')}",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ─── Endpoints: Fila de Tarefas ─────────────────────────────────────────────


@app.post("/fila/analise", status_code=201)
def enfileirar_analise(req: FilaAnaliseRequest, db: Session = Depends(get_db)):
    jobs_enfileirados = []
    for commit_id in req.commit_ids:
        commit = (
            db.query(models.Commit)
            .filter(models.Commit.id.like(f"{commit_id}%"))
            .first()
        )
        if not commit:
            continue

        job = models.Fila(
            tipo="analise",
            commit_id=commit.id,
            modelo=req.modelo,
            status="pending",
            criado_em=datetime.now().isoformat(),
        )
        db.add(job)
        db.flush()

        task = analisar_commit_task.delay(
            commit.id,
            commit.diff_raw,
            True,  # força re-análise
            req.modelo,
            job.id,
        )
        job.task_id = task.id
        jobs_enfileirados.append(job.id)

    db.commit()
    return {"ok": True, "job_ids": jobs_enfileirados}


@app.post("/fila/envio", status_code=201)
def enfileirar_envio(req: FilaEnvioRequest, db: Session = Depends(get_db)):
    commit = (
        db.query(models.Commit)
        .filter(models.Commit.id.like(f"{req.commit_id}%"))
        .first()
    )
    if not commit:
        raise HTTPException(status_code=404, detail="Commit não encontrado")

    analise = db.query(models.Analise).filter_by(commit_id=commit.id).first()
    if not analise:
        raise HTTPException(status_code=404, detail="Análise do commit não encontrada")

    atividades = json.loads(analise.atividades_json)
    if req.atividade_idx < 0 or req.atividade_idx >= len(atividades):
        raise HTTPException(status_code=400, detail="Índice de atividade inválido")
    _exigir_imagem(atividades[req.atividade_idx])

    job = models.Fila(
        tipo="envio",
        commit_id=commit.id,
        atividade_idx=req.atividade_idx,
        status="pending",
        criado_em=datetime.now().isoformat(),
    )
    db.add(job)
    db.flush()

    cfg = obter_config_valores()
    if not cfg.get("MUNKA_USER") or not cfg.get("MUNKA_PASS"):
        raise HTTPException(
            status_code=400, detail="Credenciais MUNKA_USER/MUNKA_PASS não configuradas"
        )

    task = enviar_atividade_task.delay(commit.id, req.atividade_idx, cfg, job.id)
    job.task_id = task.id
    db.commit()

    return {"ok": True, "job_id": job.id}


@app.post("/fila/envio-lote", status_code=201)
def enfileirar_envio_lote(req: FilaEnvioLoteRequest, db: Session = Depends(get_db)):
    """Enfileira em lote as tarefas de múltiplos commits para envio ao portal Munka.

    Para cada commit informado, varre as atividades identificadas na análise e
    enfileira aquelas que ainda não foram enviadas ou não estão em execução.
    """
    cfg = obter_config_valores()
    if not cfg.get("MUNKA_USER") or not cfg.get("MUNKA_PASS"):
        raise HTTPException(
            status_code=400, detail="Credenciais MUNKA_USER/MUNKA_PASS não configuradas"
        )

    if not req.commit_ids:
        raise HTTPException(status_code=400, detail="Nenhum commit informado")

    jobs_criados = []
    pulados_sem_imagem = []

    for commit_id in req.commit_ids:
        c_clean = commit_id.strip()
        if not c_clean:
            continue
        commit = (
            db.query(models.Commit)
            .filter(models.Commit.id.like(f"{c_clean}%"))
            .first()
        )
        if not commit:
            continue

        analise = db.query(models.Analise).filter_by(commit_id=commit.id).first()
        if not analise or not analise.atividades_json:
            continue

        try:
            atividades = json.loads(analise.atividades_json)
        except Exception:
            continue

        # Verifica histórico de atividades já enviadas
        historicos = db.query(models.Historico).filter_by(commit_id=commit.id).all()
        titulos_enviados = set(h.titulo for h in historicos)

        # Evita duplicar tarefas já pendentes ou em execução na fila
        jobs_ativos = (
            db.query(models.Fila)
            .filter(
                models.Fila.commit_id == commit.id,
                models.Fila.tipo == "envio",
                models.Fila.status.in_(["pending", "running", "paused"]),
            )
            .all()
        )
        indices_em_fila = set(
            j.atividade_idx for j in jobs_ativos if j.atividade_idx is not None
        )

        for idx, atv in enumerate(atividades):
            if idx in indices_em_fila:
                continue

            ja_enviada = atv.get("enviado") is True or atv.get("titulo") in titulos_enviados
            if ja_enviada and not req.forcar_reenvio:
                continue

            if evidencia_imagem.pendencia(atv):
                pulados_sem_imagem.append(
                    {"commit": commit.id[:8], "codigo": atv.get("codigo_id"), "titulo": atv.get("titulo")}
                )
                continue

            job = models.Fila(
                tipo="envio",
                commit_id=commit.id,
                atividade_idx=idx,
                status="pending",
                criado_em=datetime.now().isoformat(),
            )
            db.add(job)
            db.flush()

            task = enviar_atividade_task.delay(commit.id, idx, cfg, job.id)
            job.task_id = task.id
            jobs_criados.append(job.id)

    db.commit()
    return {
        "ok": True,
        "total_enfileirados": len(jobs_criados),
        "commits_processados": len(req.commit_ids),
        "job_ids": jobs_criados,
        "pulados_sem_imagem": pulados_sem_imagem,
    }


def _redespachar_job(job, cfg: dict, db: Session, resultado: Optional[dict] = None) -> bool:
    """Dispara uma nova task no Celery para um job já existente e o volta para 'pending'.

    Usado pelo reenfileiramento de falhas e pela retomada de jobs pausados.
    Retorna False quando o job não tem como ser redespachado (credenciais ou dados faltando).
    """
    from celery_tasks import (
        sincronizar_status_munka_task,
        ajustar_tarefas_munka_task,
        ajustar_tarefa_individual_task,
    )

    if job.tipo == "analise":
        commit = db.query(models.Commit).filter_by(id=job.commit_id).first()
        if not commit:
            return False
        modelo = job.modelo or cfg.get("modelo_gemini") or "Gemini 3.8 Flash"
        task = analisar_commit_task.delay(commit.id, commit.diff_raw, True, modelo, job.id)
        novo_resultado = resultado
    elif job.tipo == "envio":
        if not cfg.get("MUNKA_USER") or not cfg.get("MUNKA_PASS"):
            return False
        task = enviar_atividade_task.delay(job.commit_id, job.atividade_idx, cfg, job.id)
        novo_resultado = resultado
    elif job.tipo == "verificacao":
        task = sincronizar_status_munka_task.delay(job.id)
        novo_resultado = {**(resultado or {}), "logs": ["Reenfileirando sincronização com Munka..."]}
    elif job.tipo == "ajuste":
        res_ant = {}
        if job.resultado:
            try:
                res_ant = json.loads(job.resultado)
            except Exception:
                pass
        t_single_id = res_ant.get("tarefa_id")
        t_ids = res_ant.get("tarefas_ids") or []
        alt = res_ant.get("alteracoes") or {}
        res_ant.pop("error", None)
        if t_single_id and alt:
            res_ant["logs"] = [f"Reenfileirando ajuste individual da tarefa #{t_single_id}..."]
            task = ajustar_tarefa_individual_task.delay(t_single_id, alt, job.id)
        elif t_ids and alt:
            res_ant["logs"] = ["Reenfileirando ajuste de tarefas no Munka..."]
            task = ajustar_tarefas_munka_task.delay(t_ids, alt, job.id)
        else:
            return False
        novo_resultado = res_ant
    else:
        return False

    job.status = "pending"
    job.task_id = task.id
    job.concluido_em = None
    job.resultado = json.dumps(novo_resultado, ensure_ascii=False) if novo_resultado else None
    return True


@app.post("/fila/retry-failed")
def reenfileirar_tarefas_com_falha(commit_id: Optional[str] = None, db: Session = Depends(get_db)):
    """Reenfileira tarefas da fila que estão com status 'error', opcionalmente filtrando por commit_id."""
    query = db.query(models.Fila).filter_by(status="error")
    if commit_id:
        query = query.filter(models.Fila.commit_id.like(f"{commit_id}%"))
    jobs_com_erro = query.all()
    if not jobs_com_erro:
        return {"ok": True, "re_enqueued": 0, "message": "Nenhuma tarefa com falha para reenfileirar."}

    cfg = obter_config_valores()
    count = 0
    for job in jobs_com_erro:
        if _redespachar_job(job, cfg, db):
            count += 1
            # Commit por job: a task já foi disparada, o banco não pode ficar para trás
            db.commit()

    return {"ok": True, "re_enqueued": count, "message": f"{count} tarefa(s) reenfileirada(s) com sucesso!"}


# Só análises e envios ainda não iniciados podem ser pausados: um envio em execução
# está no meio de uma automação no portal e interrompê-lo deixaria a tarefa pela metade.
TIPOS_PAUSAVEIS = ("analise", "envio")


class FilaPausaRequest(BaseModel):
    job_ids: Optional[List[int]] = None  # vazio/None = todos os elegíveis
    commit_id: Optional[str] = None


@app.post("/fila/pausar")
def pausar_tarefas(req: FilaPausaRequest, db: Session = Depends(get_db)):
    """Pausa jobs pendentes (análise/envio). Jobs em execução não são interrompidos."""
    query = db.query(models.Fila).filter(
        models.Fila.status == "pending", models.Fila.tipo.in_(TIPOS_PAUSAVEIS)
    )
    if req.job_ids:
        query = query.filter(models.Fila.id.in_(req.job_ids))
    if req.commit_id:
        query = query.filter(models.Fila.commit_id.like(f"{req.commit_id}%"))

    pausados = 0
    for job in query.all():
        res = {}
        if job.resultado:
            try:
                res = json.loads(job.resultado) or {}
            except Exception:
                res = {}
        if not isinstance(res, dict):
            res = {}
        revogados = list(res.get("task_ids_revogados") or [])
        if job.task_id:
            try:
                # Sem terminate: o job está pendente, só impede que um worker o pegue
                celery_app.control.revoke(job.task_id)
            except Exception as e:
                print(f"Erro ao revogar tarefa pausada no Celery: {e}")
            revogados.append(job.task_id)
        res["task_ids_revogados"] = revogados
        res["resultado"] = "PAUSADO"
        res["logs"] = (res.get("logs") or []) + ["⏸️ Tarefa pausada pelo usuário"]
        # Update condicional: se um worker pegou o job neste meio-tempo, não sobrescreve o 'running'
        alterados = (
            db.query(models.Fila)
            .filter(models.Fila.id == job.id, models.Fila.status == "pending")
            .update({"status": "paused", "resultado": json.dumps(res, ensure_ascii=False)},
                    synchronize_session=False)
        )
        pausados += alterados
    db.commit()

    nao_pausados = 0
    if req.job_ids:
        nao_pausados = len(req.job_ids) - pausados
    msg = f"{pausados} tarefa(s) pausada(s)."
    if nao_pausados:
        msg += f" {nao_pausados} não puderam ser pausadas (já em execução ou concluídas)."
    return {"ok": True, "pausados": pausados, "message": msg}


@app.post("/fila/retomar")
def retomar_tarefas(req: FilaPausaRequest, db: Session = Depends(get_db)):
    """Retoma jobs pausados, despachando uma nova task no Celery para cada um."""
    query = db.query(models.Fila).filter(models.Fila.status == "paused")
    if req.job_ids:
        query = query.filter(models.Fila.id.in_(req.job_ids))
    if req.commit_id:
        query = query.filter(models.Fila.commit_id.like(f"{req.commit_id}%"))

    cfg = obter_config_valores()
    retomados = 0
    falhas = 0
    for job in query.order_by(models.Fila.id.asc()).all():
        res = {}
        if job.resultado:
            try:
                res = json.loads(job.resultado) or {}
            except Exception:
                res = {}
        # Mantém a lista de entregas revogadas: após um restart elas ainda podem chegar ao worker
        manter = {"task_ids_revogados": res.get("task_ids_revogados") or [],
                  "logs": ["▶️ Tarefa retomada, aguardando na fila"]}
        if _redespachar_job(job, cfg, db, resultado=manter):
            retomados += 1
            db.commit()
        else:
            falhas += 1

    msg = f"{retomados} tarefa(s) retomada(s)."
    if falhas:
        msg += f" {falhas} não puderam ser retomadas (verifique credenciais do Munka)."
    return {"ok": True, "retomados": retomados, "message": msg}


@app.post("/fila/{job_id}/cancel")
def cancelar_tarefa(job_id: int, db: Session = Depends(get_db)):
    """Cancela uma tarefa da fila, revogando a execução no Celery se estiver rodando."""
    job = db.query(models.Fila).filter_by(id=job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Tarefa não encontrada")
    
    # Se a tarefa está rodando, revoga do Celery
    if job.task_id and job.status in ("pending", "running"):
        try:
            # SIGTERM é mais seguro que SIGKILL para subprocessos Playwright e evita EPIPE em cascata.
            celery_app.control.revoke(job.task_id, terminate=True, signal='SIGTERM')
        except Exception as e:
            print(f"Erro ao revogar tarefa do Celery: {e}")
    
    # Atualiza status no banco
    job.status = "error"
    job.resultado = json.dumps({
        "resultado": "CANCELADO",
        "logs": ["❌ Tarefa cancelada pelo usuário"]
    }, ensure_ascii=False)
    job.concluido_em = datetime.now().isoformat()
    db.commit()
    
    return {"ok": True, "message": "Tarefa cancelada com sucesso!"}


@app.post("/fila/{job_id}/verificar")
def verificar_lancamento_tarefa(job_id: int, db: Session = Depends(get_db)):
    """Executa tarefa assíncrona de verificação do lançamento no portal.
    Não cria uma nova linha na fila, atualiza o resultado da própria tarefa.
    """
    target_job = db.query(models.Fila).filter_by(id=job_id).first()
    if not target_job:
        raise HTTPException(status_code=404, detail="Tarefa da fila não encontrada")

    from celery_tasks import verificar_lancamento_task
    task = verificar_lancamento_task.delay(target_job.id)

    return {"ok": True, "task_id": task.id, "message": "Verificação enfileirada com sucesso!"}


@app.post("/fila/{job_id}/corrigir", status_code=201)
def corrigir_lancamento_tarefa(job_id: int, db: Session = Depends(get_db)):
    """Enfileira uma tarefa assíncrona para abrir a tarefa no portal Munka
    e corrigir automaticamente quaisquer desconformidades nos campos (Serviço, Data Fim, Status).
    """
    target_job = db.query(models.Fila).filter_by(id=job_id).first()
    if not target_job:
        raise HTTPException(status_code=404, detail="Tarefa da fila não encontrada")

    job_correcao = models.Fila(
        tipo="envio",
        commit_id=target_job.commit_id,
        atividade_idx=target_job.atividade_idx,
        status="pending",
        criado_em=datetime.now().isoformat(),
    )
    db.add(job_correcao)
    db.flush()

    from celery_tasks import corrigir_lancamento_task
    task = corrigir_lancamento_task.delay(target_job.id, job_correcao.id)
    job_correcao.task_id = task.id
    db.commit()

    return {"ok": True, "job_id": job_correcao.id, "message": "Correção automática enfileirada com sucesso!"}


@app.post("/fila/notificacoes/lidas")
def marcar_notificacoes_lidas(req: NotificacoesLidasRequest, db: Session = Depends(get_db)):
    """Marca como lidas as notificações de 'tarefas movidas' (jobs de verificação).

    A marca fica no próprio ``Fila.resultado`` (``notificacao_lida_em``), então sobrevive a
    recarregar a página e vale em qualquer navegador.
    """
    if not req.job_ids:
        return {"ok": True, "marcadas": 0}
    agora = datetime.now().isoformat()
    marcadas = 0
    jobs = db.query(models.Fila).filter(models.Fila.id.in_(req.job_ids), models.Fila.tipo == "verificacao").all()
    for j in jobs:
        try:
            dados = json.loads(j.resultado) if j.resultado else {}
        except Exception:
            dados = {}
        if not isinstance(dados, dict):
            dados = {}
        if not dados.get("notificacao_lida_em"):
            dados["notificacao_lida_em"] = agora
            j.resultado = json.dumps(dados, ensure_ascii=False)
            marcadas += 1
    db.commit()
    return {"ok": True, "marcadas": marcadas}


@app.get("/fila")
def listar_fila(db: Session = Depends(get_db)):
    jobs = db.query(models.Fila).order_by(models.Fila.criado_em.desc()).all()
    resultado = []
    for j in jobs:
        commit = db.query(models.Commit).filter_by(id=j.commit_id).first()
        mensagem = commit.mensagem if commit else "(sem commit)"

        titulo_atividade = None
        if j.tipo == "envio" and commit:
            analise = db.query(models.Analise).filter_by(commit_id=commit.id).first()
            if analise:
                try:
                    atividades = json.loads(analise.atividades_json)
                    if j.atividade_idx is not None and 0 <= j.atividade_idx < len(
                        atividades
                    ):
                        titulo_atividade = atividades[j.atividade_idx].get("titulo")
                except:
                    pass

        if not titulo_atividade:
            if j.tipo == "verificacao":
                titulo_atividade = "Sincronização de Status com Munka"
                mensagem = "Varredura de status na listagem do portal Munka"
            elif j.tipo == "ajuste":
                res_obj = None
                if j.resultado:
                    try:
                        res_obj = json.loads(j.resultado)
                    except Exception:
                        pass
                if isinstance(res_obj, dict) and res_obj.get("titulo"):
                    t_id_str = f"#{res_obj.get('tarefa_id')} - " if res_obj.get('tarefa_id') else ""
                    titulo_atividade = f"{t_id_str}{res_obj.get('titulo')}"
                else:
                    titulo_atividade = "Ajuste de Tarefas no Munka"
                mensagem = "Ajuste de campos no portal Munka"

        resultado_data = None
        if j.resultado:
            try:
                resultado_data = json.loads(j.resultado)
                if isinstance(resultado_data, dict) and j.status == "done" and not resultado_data.get("task_url"):
                    cfg_valores = obter_config_valores()
                    munka_url = cfg_valores.get("MUNKA_URL", "").rstrip("/")
                    if munka_url:
                        resultado_data["task_url"] = f"{munka_url}/tarefamodelview/list/?"
            except:
                resultado_data = {"logs": [], "resultado": j.resultado}

        if j.task_id and j.status in ("pending", "running"):
            try:
                task_res = celery_app.AsyncResult(j.task_id)
                if task_res.state == "FAILURE":
                    # Se um job de ajuste/verificacao ficou em pending porque o worker anterior falhou antes de iniciar, reenfileira 1x automaticamente
                    if j.status == "pending" and j.tipo in ("ajuste", "verificacao") and isinstance(resultado_data, dict) and not resultado_data.get("auto_retried"):
                        resultado_data["auto_retried"] = True
                        if j.tipo == "ajuste":
                            alt = resultado_data.get("alteracoes") or {}
                            t_single_id = resultado_data.get("tarefa_id")
                            t_ids = resultado_data.get("tarefas_ids") or []
                            if t_single_id and alt:
                                from celery_tasks import ajustar_tarefa_individual_task
                                new_task = ajustar_tarefa_individual_task.delay(t_single_id, alt, j.id)
                                j.task_id = new_task.id
                                j.resultado = json.dumps(resultado_data, ensure_ascii=False)
                                db.commit()
                            elif t_ids and alt:
                                new_task = ajustar_tarefas_munka_task.delay(t_ids, alt, j.id)
                                j.task_id = new_task.id
                                j.resultado = json.dumps(resultado_data, ensure_ascii=False)
                                db.commit()
                        elif j.tipo == "verificacao":
                            new_task = sincronizar_status_munka_task.delay(j.id)
                            j.task_id = new_task.id
                            j.resultado = json.dumps(resultado_data, ensure_ascii=False)
                            db.commit()
                    else:
                        err_str = str(task_res.result) if task_res.result else "Falha na execução da tarefa no worker"
                        if not isinstance(resultado_data, dict):
                            resultado_data = {}
                        resultado_data["resultado"] = "ERRO"
                        resultado_data["error"] = err_str
                        logs_atuais = resultado_data.get("logs") or []
                        logs_atuais.append(f"❌ Erro no worker: {err_str}")
                        resultado_data["logs"] = logs_atuais
                        j.status = "error"
                        j.resultado = json.dumps(resultado_data, ensure_ascii=False)
                        j.concluido_em = datetime.now().isoformat()
                        db.commit()
                elif j.status == "running" and task_res and task_res.info and isinstance(task_res.info, dict):
                    live_logs = task_res.info.get("logs", [])
                    if live_logs:
                        if not resultado_data:
                            resultado_data = {"resultado": "RUNNING", "logs": live_logs}
                        else:
                            resultado_data["logs"] = live_logs
            except Exception:
                pass

        resultado.append(
            {
                "id": j.id,
                "tipo": j.tipo,
                "commit_id": j.commit_id,
                "atividade_idx": j.atividade_idx,
                "modelo": j.modelo,
                "status": j.status,
                "task_id": j.task_id,
                "resultado": resultado_data,
                "criado_em": j.criado_em,
                "concluido_em": j.concluido_em,
                "commit_mensagem": mensagem,
                "titulo_atividade": titulo_atividade,
            }
        )
    return resultado


@app.delete("/fila/{job_id}", status_code=204)
def remover_job_fila(job_id: int, db: Session = Depends(get_db)):
    job = db.query(models.Fila).filter_by(id=job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job não encontrado")

    if job.status not in ("pending", "paused", "done", "error"):
        if job.task_id:
            try:
                celery_app.control.revoke(job.task_id, terminate=True)
            except:
                pass

    db.delete(job)
    db.commit()


@app.post("/fila/limpar-meses-anteriores")
def limpar_fila_meses_anteriores(db: Session = Depends(get_db)):
    """Remove da fila de execução todos os itens concluídos ou com erro criados antes do mês atual."""
    primeiro_dia_mes = datetime(datetime.now().year, datetime.now().month, 1).isoformat()
    jobs_antigos = db.query(models.Fila).filter(
        models.Fila.criado_em < primeiro_dia_mes,
        models.Fila.status.in_(["done", "error"])
    ).all()

    ids_antigos = [j.id for j in jobs_antigos]
    if ids_antigos:
        db.query(models.FilaLogsHistorico).filter(models.FilaLogsHistorico.fila_id.in_(ids_antigos)).delete(synchronize_session=False)
        db.query(models.Fila).filter(models.Fila.id.in_(ids_antigos)).delete(synchronize_session=False)
        db.commit()

    return {
        "ok": True,
        "removidos": len(ids_antigos),
        "message": f"{len(ids_antigos)} tarefas da fila de meses anteriores foram removidas com sucesso."
    }


# ─── Fila Logs Historico Endpoints ──────────────────────────────────────────

class DeleteMultipleLogsRequest(BaseModel):
    ids: List[int]


@app.get("/fila-logs")
def listar_fila_logs(db: Session = Depends(get_db)):
    logs_hist = db.query(models.FilaLogsHistorico).order_by(models.FilaLogsHistorico.criado_em.desc()).all()
    resultado = []
    for log_item in logs_hist:
        commit = db.query(models.Commit).filter_by(id=log_item.commit_id).first() if log_item.commit_id else None
        mensagem = commit.mensagem if commit else "(sem commit)"

        titulo_atividade = None
        if log_item.tipo == "envio" and commit:
            analise = db.query(models.Analise).filter_by(commit_id=commit.id).first()
            if analise:
                try:
                    atividades = json.loads(analise.atividades_json)
                    if log_item.atividade_idx is not None and 0 <= log_item.atividade_idx < len(atividades):
                        titulo_atividade = atividades[log_item.atividade_idx].get("titulo")
                except Exception:
                    pass

        logs_data = []
        if log_item.logs:
            try:
                logs_data = json.loads(log_item.logs)
            except Exception:
                logs_data = [log_item.logs]

        resultado.append(
            {
                "id": log_item.id,
                "fila_id": log_item.fila_id,
                "tipo": log_item.tipo,
                "commit_id": log_item.commit_id,
                "atividade_idx": log_item.atividade_idx,
                "tentativa": log_item.tentativa,
                "status": log_item.status,
                "logs": logs_data,
                "criado_em": log_item.criado_em,
                "commit_mensagem": mensagem,
                "titulo_atividade": titulo_atividade,
            }
        )
    return resultado


@app.delete("/fila-logs/{log_id}", status_code=204)
def remover_log_individual(log_id: int, db: Session = Depends(get_db)):
    log_item = db.query(models.FilaLogsHistorico).filter_by(id=log_id).first()
    if not log_item:
        raise HTTPException(status_code=404, detail="Log não encontrado")
    db.delete(log_item)
    db.commit()


@app.post("/fila-logs/delete-multiple")
def remover_multiplos_logs(payload: DeleteMultipleLogsRequest, db: Session = Depends(get_db)):
    if not payload.ids:
        return {"ok": True, "removed": 0}
    db.query(models.FilaLogsHistorico).filter(models.FilaLogsHistorico.id.in_(payload.ids)).delete(synchronize_session=False)
    db.commit()
    return {"ok": True, "removed": len(payload.ids)}


# ─── Rate Limit & Model Monitoring Endpoints ───────────────────────────────

class AtualizarModelLimitsRequest(BaseModel):
    rpm_limit: Optional[int] = None
    tpm_limit: Optional[int] = None
    rpd_limit: Optional[int] = None


class TestCallRequest(BaseModel):
    model_id: str


@app.get("/modelos/limits")
def obter_limites_modelos():
    """Retorna a listagem de modelos habilitados e suas métricas de uso em tempo real."""
    return rate_limiter.get_all_models_status()


@app.put("/modelos/limits/{model_id}")
def atualizar_limites_modelo(model_id: str, req: AtualizarModelLimitsRequest):
    """Atualiza as configurações de limites de requisições/tokens para um determinado modelo."""
    ok = rate_limiter.update_model_limits(
        model_id=model_id,
        rpm_limit=req.rpm_limit,
        tpm_limit=req.tpm_limit,
        rpd_limit=req.rpd_limit,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Modelo não encontrado")
    return {"ok": True}


@app.post("/modelos/test-call")
def testar_chamada_modelo(req: TestCallRequest):
    """Simula uma requisição para testar a atualização dinâmica do contador de métricas."""
    rate_limiter.record_call(req.model_id, tokens=1500)
    return {"ok": True, "metrics": rate_limiter.get_metrics(req.model_id)}


@app.post("/modelos/reset")
def resetar_metricas_modelos():
    """Reseta todos os contadores de requisições e tokens."""
    rate_limiter.reset_metrics()
    return {"ok": True}


# --- ENDPOINTS DE BACKUP AUTOMÁTICO E TESTE DE PING ---
from backup import gerar_backup_json_e_sql, verificar_ping_munka, obter_diretorio_backup


@app.on_event("startup")
def startup_backup_e_ping():
    try:
        gerar_backup_json_e_sql()
    except Exception as e:
        print(f"[Startup Backup Error] {e}", flush=True)


# Jobs de sincronização "presos" (container derrubado no meio) não bloqueiam o próximo startup.
SYNC_STARTUP_JANELA_MIN = 30


def enfileirar_sincronizacao_inicial(db: Session) -> Optional[int]:
    """Enfileira UM job de sincronização de status do mês com o portal Munka.

    Só atualiza o nosso lado (status_munka/status do Histórico); nada é alterado no portal.
    Pula quando faltam credenciais ou já existe job de verificação recente pendente/rodando.
    Retorna o id do job criado ou None.
    """
    cfg = obter_config_valores()
    if not cfg.get("MUNKA_USER") or not cfg.get("MUNKA_PASS") or not cfg.get("MUNKA_URL"):
        print("[Startup Sync] Credenciais do Munka ausentes; sincronização inicial ignorada.", flush=True)
        return None

    limite = (datetime.now() - timedelta(minutes=SYNC_STARTUP_JANELA_MIN)).isoformat()
    em_andamento = (
        db.query(models.Fila)
        .filter(
            models.Fila.tipo == "verificacao",
            models.Fila.status.in_(("pending", "running")),
            models.Fila.criado_em >= limite,
        )
        .first()
    )
    if em_andamento:
        print(f"[Startup Sync] Job #{em_andamento.id} já em andamento; nada a fazer.", flush=True)
        return None

    from celery_tasks import sincronizar_status_munka_task

    job = models.Fila(
        tipo="verificacao",
        commit_id="",
        status="pending",
        resultado=json.dumps(
            {"resultado": "PENDING", "logs": ["Sincronização do mês agendada."]},
            ensure_ascii=False,
        ),
        criado_em=datetime.now().isoformat(),
    )
    db.add(job)
    db.flush()
    job.task_id = sincronizar_status_munka_task.delay(job.id).id
    db.commit()
    print(f"[Startup Sync] Job #{job.id} enfileirado.", flush=True)
    return job.id


@app.on_event("startup")
def startup_sincronizar_status_mes():
    try:
        with SessionLocal() as db:
            enfileirar_sincronizacao_inicial(db)
    except Exception as e:
        print(f"[Startup Sync Error] {e}", flush=True)


@app.post("/backup/criar")
def criar_backup_manual():
    """Gera imediatamente um backup em formato JSON e SQL de todas as tabelas."""
    try:
        res = gerar_backup_json_e_sql()
        return res
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao gerar backup: {str(e)}")


@app.get("/backup/listar")
def listar_backups():
    """Lista todos os arquivos de backup salvos no diretório de dados."""
    dir_backup = obter_diretorio_backup()
    arquivos = []
    if os.path.exists(dir_backup):
        for f in sorted(os.listdir(dir_backup), reverse=True):
            if f.endswith(".json") or f.endswith(".sql"):
                path_f = os.path.join(dir_backup, f)
                arquivos.append({
                    "nome": f,
                    "tamanho_bytes": os.path.getsize(path_f),
                    "modificado_em": datetime.fromtimestamp(os.path.getmtime(path_f)).isoformat()
                })
    return {"ok": True, "diretorio": dir_backup, "backups": arquivos, "arquivos": arquivos}


@app.get("/ping-munka")
def testar_ping_munka():
    """Realiza um teste de conectividade rápida com o portal Munka."""
    cfg = obter_config_valores()
    munka_url = cfg.get("MUNKA_URL", "")
    ok, msg = verificar_ping_munka(munka_url)
    return {"ok": ok, "mensagem": msg, "munka_url": munka_url}

