"""Print de tela das atividades: regra de obrigatoriedade e arquivo temporário até o envio ao Munka.

A imagem não vai para o banco: fica em ``DIR`` (volume ``/data`` compartilhado com o worker de envios)
só até ser anexada no Munka, e a atividade guarda apenas a referência em ``imagem_evidencia``.
"""

import base64
import binascii
import html
import os
import uuid
from datetime import datetime

# Serviços de tela: o validador devolve o card sem print (feedback de nov/2026).
CODIGOS_COM_IMAGEM = {"21b", "62a", "62b", "16"}

DIR = os.environ.get("EVIDENCIAS_TMP_DIR", "/data/evidencias_tmp")
TAMANHO_MAX = 3 * 1024 * 1024

_ASSINATURAS = {
    b"\x89PNG\r\n\x1a\n": ("png", "image/png"),
    b"\xff\xd8\xff": ("jpg", "image/jpeg"),
}


def exige_imagem(codigo_id) -> bool:
    return str(codigo_id or "").strip().lower() in CODIGOS_COM_IMAGEM


def _tipo(conteudo: bytes):
    for assinatura, tipo in _ASSINATURAS.items():
        if conteudo.startswith(assinatura):
            return tipo
    if conteudo[:4] == b"RIFF" and conteudo[8:12] == b"WEBP":
        return ("webp", "image/webp")
    return None


def salvar(data_base64: str) -> dict:
    """Valida e grava a imagem. Aceita base64 puro ou data URL. Devolve os metadados a guardar na atividade."""
    bruto = (data_base64 or "").split(",", 1)[-1] if (data_base64 or "").startswith("data:") else (data_base64 or "")
    try:
        conteudo = base64.b64decode(bruto, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("Imagem inválida (base64 malformado).")
    if not conteudo:
        raise ValueError("Imagem vazia.")
    if len(conteudo) > TAMANHO_MAX:
        raise ValueError("Imagem maior que 3 MB. Recorte ou salve em JPEG.")
    tipo = _tipo(conteudo)
    if not tipo:
        raise ValueError("Formato não suportado. Use PNG, JPEG ou WEBP.")
    os.makedirs(DIR, exist_ok=True)
    nome = f"{uuid.uuid4().hex}.{tipo[0]}"
    with open(os.path.join(DIR, nome), "wb") as f:
        f.write(conteudo)
    return {"arquivo": nome, "tamanho": len(conteudo)}


def caminho(nome: str | None) -> str | None:
    if not nome or os.path.basename(nome) != nome:
        return None
    p = os.path.join(DIR, nome)
    return p if os.path.isfile(p) else None


def mime(nome: str) -> str:
    return {"png": "image/png", "webp": "image/webp"}.get(nome.rsplit(".", 1)[-1].lower(), "image/jpeg")


def apagar(nome: str | None) -> None:
    p = caminho(nome)
    if p:
        try:
            os.remove(p)
        except OSError:
            pass


def caminho_da_atividade(atividade: dict) -> str | None:
    return caminho((atividade.get("imagem_evidencia") or {}).get("arquivo"))


def pendencia(atividade: dict) -> str | None:
    """Mensagem de bloqueio quando o serviço exige print e ele não está disponível; ``None`` se pode enviar."""
    codigo = atividade.get("codigo_id")
    if not exige_imagem(codigo):
        return None
    info = atividade.get("imagem_evidencia") or {}
    if caminho(info.get("arquivo")) or info.get("enviada_em"):
        return None
    titulo = atividade.get("titulo") or "atividade sem título"
    return (
        f"Imagem obrigatória ausente para {codigo} — '{titulo}'. "
        "Anexe o print da tela impactada antes de enviar ao Munka."
    )


def secao_html(caminho_imagem: str, legenda: str | None = None) -> str:
    """Bloco 'Print da tela impactada' com a imagem embutida, no formato aceito pelo validador."""
    with open(caminho_imagem, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    legenda_html = f"<p><strong>{html.escape(legenda)}</strong></p>" if legenda else ""
    return (
        '<hr><h4>Print da tela impactada</h4>'
        f"{legenda_html}"
        f'<p><img style="max-width:100%;border:1px solid #d0d7de;" '
        f'src="data:{mime(caminho_imagem)};base64,{b64}" alt="Print da tela impactada"></p>'
    )


def marcar_enviada(atividade: dict) -> None:
    info = atividade.get("imagem_evidencia") or {}
    apagar(info.get("arquivo"))
    info["arquivo"] = None
    info["enviada_em"] = datetime.now().isoformat()
    atividade["imagem_evidencia"] = info
