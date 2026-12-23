# -*- coding: utf-8 -*-
"""Site_CIEVS - Painel de notícias em saúde para apoio ao CIEVS.

Base: portal da Fundação de Vigilância em Saúde do Amazonas - Dra. Rosemary
Costa Pinto (FVS-RCP), https://www.fvs.am.gov.br/ — notícias do /noticias,
identidade visual e atalhos institucionais. Complementa com fontes RSS
públicas do Amazonas e do Brasil, filtra por assuntos de saúde e exibe em um
site local na rede interna.

Uso:
    py -3 Site_CIEVS.py
Opcional (variáveis de ambiente):
    set PORT=3000
    set HOST=0.0.0.0
    set REDE_PERMITIDA=192.168.0.0/16, 127.0.0.1/32
    set SENHA_ACESSO=         (desligada por padrão; ligar só se solicitado)
    set LOG_ACESSO=0          (desliga o log mínimo)
"""

from __future__ import annotations

import base64
import gzip
import hmac
import html
import ipaddress
import os
import re
import socket
import ssl
import sys
import threading
import time
import traceback
import unicodedata
import webbrowser
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urljoin, urlparse
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

# ---------------------------------------------------------------------------
# Configuração
# ---------------------------------------------------------------------------
PORT = int(os.environ.get("PORT", "3000"))
# 0.0.0.0 permite acesso de outros computadores da mesma rede interna.
# Não fazer redirecionamento de porta (port forwarding) no roteador.
HOST = os.environ.get("HOST", "0.0.0.0")
CACHE_TTL_SECONDS = 10 * 60  # 10 minutos
ATUALIZACAO_AUTOMATICA_MS = 10 * 60 * 1000  # recarrega a página a cada 10 min
MAX_POR_FONTE = 12
TIMEOUT_SECONDS = 12

# --- Segurança --------------------------------------------------------------
# Sem modo debug: nenhum traceback ou arquivo do disco é servido ao cliente.
DEBUG = False

# Senha opcional, DESLIGADA por padrão. Para ligar (se o Hélio pedir), definir
# a variável de ambiente SENHA_ACESSO antes de iniciar, por exemplo:
#     set SENHA_ACESSO=senha Definida Pelo Gestor
# O site passa a exigir autenticação HTTP Basic (usuário: cievs).
SENHA_ACESSO = os.environ.get("SENHA_ACESSO", "").strip()

# Restrição de rede em camada de aplicação, além do Firewall do Windows.
# Ajuste para o intervalo/IPs dos computadores do CIEVS quando confirmados.
REDE_PERMITIDA = os.environ.get(
    "REDE_PERMITIDA", "192.168.0.0/16, 127.0.0.1/32"
)
_REDES_PERMITIDAS = [
    ipaddress.ip_network(item.strip(), strict=False)
    for item in REDE_PERMITIDA.split(",")
    if item.strip()
]

# Log de acesso mínimo: somente data/hora, rota e status — SEM IP, sem
# User-Agent, sem cookies. Apagado automaticamente após 90 dias.
LOG_ACESSO = os.environ.get("LOG_ACESSO", "1").strip() != "0"
LOG_RETENCAO_DIAS = 90
LOG_ARQUIVO = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "acesso.log"
)

# --- LGPD -------------------------------------------------------------------
# TODO: preencher com o e-mail oficial do encarregado de dados da FVS.
# Deixado em branco de propósito — não inventar endereço.
EMAIL_ENCARREGADO_FVS = ""
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36 "
    "(Site_CIEVS - monitor de notícias públicas)"
)

# Base do painel: portal oficial da FVS-RCP/AM (sem feed RSS; lido via HTML).
FVS_BASE = "https://www.fvs.am.gov.br"
FVS_NOTICIAS = FVS_BASE + "/noticias"
FVS_PAGINAS = 2  # 20 notícias por página

# Atalhos para o portal FVS-RCP, exibidos no topo do painel.
ATALHOS_FVS = [
    ("Painéis de Dados", FVS_BASE + "/dadossaude"),
    ("Boletim Epidemiológico", FVS_BASE + "/boletim-epidemiologico"),
    ("Revista Vigilância em Pauta", FVS_BASE + "/revista-vigilancia"),
    ("Notícias FVS-RCP", FVS_NOTICIAS),
    ("Ouvidoria", FVS_BASE + "/#ouvidoria"),
]

# Fontes RSS/Atom complementares. Edite livremente: (região, nome, url)
# região: "Amazonas" ou "Brasil"
FONTES = [
    ("Brasil", "Ministério da Saúde", "https://www.gov.br/saude/pt-br/assuntos/noticias/RSS"),
    ("Brasil", "Agência Brasil – Saúde", "https://agenciabrasil.ebc.com.br/rss/saude/feed.xml"),
    ("Brasil", "G1 Ciência e Saúde", "https://g1.globo.com/rss/g1/ciencia-e-saude/"),
    ("Amazonas", "G1 Amazonas", "https://g1.globo.com/rss/g1/am/amazonas/"),
    ("Amazonas", "Portal Amazonas", "https://portaldoamazonas.com.br/feed/"),
]

# Fontes exclusivas de saúde passam direto, sem filtro por palavra-chave.
FONTES_EXCLUSIVAS_SAUDE = {
    "FVS-RCP",
    "Ministério da Saúde",
    "Agência Brasil – Saúde",
    "G1 Ciência e Saúde",
}

# Filtro apertado para fontes gerais (G1 Amazonas, Portal Amazonas):
# só entra se o título ou o resumo contiver um destes termos.
TERMOS_SAUDE = [
    # Doenças e agravos de vigilância (CIEVS / FVS-RCP)
    "dengue", "malária", "oropouche", "febre oropouche", "arbovirose",
    "arbovírus", "chikungunya", "zika", "febre amarela", "febre tifoide",
    "leptospirose", "hanseníase", "tuberculose", "covid", "coronavírus",
    "mpox", "monkeypox", "sarampo", "rubéola", "coqueluche", "meningite",
    "pneumonia", "influenza", "gripe", "cólera", "raiva", "toxoplasmose",
    "doença", "doenças", "doentes", "surto", "epidemia", "pandemia",
    "contágio", "transmissão", "infecção", "infectado", "febre",
    "câncer", "diabetes", "hipertensão", "obesidade", "saúde mental",
    # Vacinação e assistência
    "vacinação", "vacina", "vacinar", "imunização", "dose", "reforço",
    "sus", "e-sus", "hospital", "hospitais", "clínica", "posto de saúde",
    "ubs", "upa", "pronto socorro", "leito", "uti", "samu", "ambulância",
    "emergência", "paciente", "tratamento", "diagnóstico", "exame",
    "cirurgia", "remédio", "medicamento", "sangue", "hemorio",
    "hemotransfusão", "óbito", "morte por",
    # Profissionais e gestão
    "médico", "médica", "enfermeiro", "enfermeira", "agente de saúde",
    "agente comunitário", "profissional de saúde", "trabalhador da saúde",
    "secretaria de saúde", "ses-am", "ses", "fvs", "fvs-rcp", "rcp",
    "cievs", "vigilância epidemiológica", "vigilância em saúde",
    "vigilância sanitária", "notificação", "notificar", "alerta epidemiológico",
    "plano de contingência", "caso confirmado", "caso suspeito",
    # Vetores, saneamento e promoção
    "aedes", "mosquito", "vetor", "controle vetorial", "fumacê",
    "saneamento", "água potável", "esgoto", "amamentação", "maternidade",
    "gestante", "parto", "nutrição", "dependente químico", "drogas",
    "álcool", "tabagismo",
]


# ---------------------------------------------------------------------------
# Modelos
# ---------------------------------------------------------------------------
@dataclass
class Noticia:
    titulo: str
    link: str
    resumo: str
    data: Optional[datetime]
    fonte: str
    regiao: str

    @property
    def data_ts(self) -> float:
        if self.data is None:
            return 0.0
        try:
            return self.data.timestamp()
        except Exception:
            return 0.0

    @property
    def data_texto(self) -> str:
        if self.data is None:
            return "Data não informada"
        try:
            local = self.data.astimezone()
            return local.strftime("%d/%m/%Y às %H:%M")
        except Exception:
            return "Data não informada"


@dataclass
class StatusFonte:
    nome: str
    regiao: str
    url: str
    ok: bool
    quantidade: int = 0
    erro: str = ""


# ---------------------------------------------------------------------------
# Filtro de saúde
# ---------------------------------------------------------------------------
def _normalizar(texto: str) -> str:
    if not texto:
        return ""
    sem_acento = "".join(
        c for c in unicodedata.normalize("NFD", texto.lower())
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"[^a-z0-9]+", " ", sem_acento).strip()


_PADROES_SAUDE = [
    re.compile(r"(?<![a-z0-9])" + re.escape(_normalizar(t)) + r"(?![a-z0-9])")
    for t in set(TERMOS_SAUDE)
]


def _eh_saude(noticia: Noticia) -> bool:
    if noticia.fonte in FONTES_EXCLUSIVAS_SAUDE:
        return True
    texto = _normalizar(noticia.titulo + " " + noticia.resumo)
    return any(p.search(texto) for p in _PADROES_SAUDE)


# ---------------------------------------------------------------------------
# Coleta e parsing de RSS / Atom
# ---------------------------------------------------------------------------
def _url_segura(url: Optional[str]) -> str:
    """Só aceita links http/https com host válido (bloqueia javascript:, data:, etc.)."""
    if not url:
        return ""
    valor = url.strip()
    if any(ord(c) < 32 for c in valor):
        return ""
    try:
        p = urlparse(valor)
        if p.scheme.lower() in ("http", "https") and p.netloc:
            return valor
    except Exception:
        pass
    return ""


def _limpar_texto(valor: Optional[str]) -> str:
    if not valor:
        return ""
    texto = valor.strip()
    out = []
    dentro_tag = False
    for ch in texto:
        if ch == "<":
            dentro_tag = True
            continue
        if ch == ">":
            dentro_tag = False
            continue
        if not dentro_tag and (ord(ch) >= 32 or ch in "\t\n\r"):
            out.append(ch)
    texto = html.unescape("".join(out))
    return " ".join(texto.split()).strip()


def _cortar(texto: str, limite: int = 300) -> str:
    if len(texto) <= limite:
        return texto
    return texto[:limite].rsplit(" ", 1)[0] + "..."


def _parse_data(valor: Optional[str]) -> Optional[datetime]:
    if not valor:
        return None
    valor = valor.strip()
    try:
        dt = parsedate_to_datetime(valor)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        pass
    formatos = [
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S.%fZ",
        "%Y-%m-%d %H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ]
    v = valor.replace("Z", "+00:00")
    for fmt in formatos:
        try:
            dt = datetime.strptime(v, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            continue
    try:
        dt = datetime.fromisoformat(v)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _texto_filhos(elem: ET.Element, nomes: List[str]) -> str:
    for child in list(elem):
        tag = child.tag.split("}", 1)[-1].lower()
        if tag in nomes:
            if tag == "link":
                href = child.attrib.get("href")
                if href:
                    return href.strip()
            if child.text and child.text.strip():
                return child.text.strip()
            texto = "".join(child.itertext()).strip()
            if texto:
                return texto
    return ""


def _achar_link(elem: ET.Element) -> str:
    for child in list(elem):
        tag = child.tag.split("}", 1)[-1].lower()
        if tag == "link":
            href = child.attrib.get("href")
            rel = (child.attrib.get("rel") or "alternate").lower()
            if href and rel == "alternate":
                return href.strip()
    for child in list(elem):
        tag = child.tag.split("}", 1)[-1].lower()
        if tag == "link":
            href = child.attrib.get("href")
            if href:
                return href.strip()
            if child.text:
                return child.text.strip()
    return ""


def _iter_itens(root: ET.Element):
    candidatos = []
    for child in list(root):
        if child.tag.split("}", 1)[-1].lower() == "channel":
            candidatos.extend(
                c for c in list(child)
                if c.tag.split("}", 1)[-1].lower() == "item"
            )
    candidatos.extend(
        c for c in list(root)
        if c.tag.split("}", 1)[-1].lower() in ("entry", "item")
    )
    candidatos.extend(
        e for e in root.iter()
        if e.tag.split("}", 1)[-1].lower() in ("item", "entry")
    )
    vistos = set()
    for elem in candidatos:
        if id(elem) not in vistos:
            vistos.add(id(elem))
            yield elem


def _parse_feed(conteudo: bytes, fonte: str, regiao: str) -> List[Noticia]:
    texto = None
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            texto = conteudo.decode(enc)
            break
        except Exception:
            continue
    if texto is None:
        texto = conteudo.decode("utf-8", errors="replace")
    texto = texto.lstrip("\ufeff").lstrip()
    root = ET.fromstring(texto)

    noticias: List[Noticia] = []
    vistos = set()
    for item in _iter_itens(root):
        titulo = _limpar_texto(_texto_filhos(item, ["title"]))
        link = _url_segura(_achar_link(item) or _texto_filhos(item, ["guid", "id"]))
        resumo = _limpar_texto(
            _texto_filhos(item, ["description", "summary", "content", "subtitle"])
        )
        data = _parse_data(
            _texto_filhos(item, ["pubdate", "published", "updated", "date", "dc:date"])
        )
        if not titulo or not link:
            continue
        chave = link.strip()
        if chave in vistos:
            continue
        vistos.add(chave)
        noticias.append(
            Noticia(
                titulo=titulo,
                link=link.strip(),
                resumo=_cortar(resumo),
                data=data,
                fonte=fonte,
                regiao=regiao,
            )
        )
        if len(noticias) >= MAX_POR_FONTE:
            break
    return noticias


def _baixar_url(url: str) -> bytes:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html, application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        "Accept-Encoding": "gzip, deflate",
    }
    req = Request(url, headers=headers)
    # Primeiro tenta SSL normal; se o ambiente usar certificado de proxy
    # incompatível, tenta novamente sem verificação.
    try:
        with urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            bruto = resp.read()
            encoding = (resp.headers.get("Content-Encoding") or "").lower()
    except URLError as e:
        if "CERTIFICATE_VERIFY_FAILED" not in str(e):
            raise
        ctx = ssl._create_unverified_context()
        with urlopen(req, timeout=TIMEOUT_SECONDS, context=ctx) as resp:
            bruto = resp.read()
            encoding = (resp.headers.get("Content-Encoding") or "").lower()

    if encoding == "gzip" or bruto[:2] == b"\x1f\x8b":
        bruto = gzip.decompress(bruto)
    elif encoding == "deflate":
        try:
            bruto = zlib.decompress(bruto)
        except zlib.error:
            bruto = zlib.decompress(bruto, -zlib.MAX_WBITS)
    return bruto


def buscar_fonte(regiao: str, nome: str, url: str) -> tuple[List[Noticia], StatusFonte]:
    try:
        bruto = _baixar_url(url)
        noticias = _parse_feed(bruto, fonte=nome, regiao=regiao)
        return noticias, StatusFonte(
            nome=nome, regiao=regiao, url=url, ok=True, quantidade=len(noticias)
        )
    except HTTPError as e:
        return [], StatusFonte(
            nome=nome, regiao=regiao, url=url, ok=False, erro=f"HTTP {e.code}"
        )
    except URLError as e:
        return [], StatusFonte(
            nome=nome, regiao=regiao, url=url, ok=False,
            erro=f"Erro de conexão: {e.reason}",
        )
    except ET.ParseError as e:
        return [], StatusFonte(
            nome=nome, regiao=regiao, url=url, ok=False,
            erro=f"Feed inválido: {e}",
        )
    except Exception as e:
        return [], StatusFonte(
            nome=nome, regiao=regiao, url=url, ok=False,
            erro=f"{type(e).__name__}: {e}",
        )


# ---------------------------------------------------------------------------
# Coleta do portal FVS-RCP (HTML de /noticias)
# ---------------------------------------------------------------------------
_MESES_PT = {
    "jan": 1, "fev": 2, "mar": 3, "abr": 4, "mai": 5, "jun": 6,
    "jul": 7, "ago": 8, "set": 9, "out": 10, "nov": 11, "dez": 12,
}
# Amazonas não observa horário de verão (UTC-4).
_TZ_AM = timezone(timedelta(hours=-4))


def _parse_data_portugues(valor: str) -> Optional[datetime]:
    """Interpreta datas do portal FVS, ex.: '23 Dez 2026'."""
    if not valor:
        return None
    partes = _limpar_texto(valor).split()
    if len(partes) != 3:
        return None
    dia, mes, ano = partes
    mes_num = _MESES_PT.get(mes[:3].lower())
    try:
        return datetime(
            int(ano), mes_num, int(dia), tzinfo=_TZ_AM
        ) if mes_num else None
    except (TypeError, ValueError):
        return None


class _ParserNoticiasFVS(HTMLParser):
    """Extrai cartões de notícia do HTML de /noticias do portal FVS-RCP."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.noticias: List[Noticia] = []
        self._data_atual: str = ""
        self._em_data: bool = False
        self._em_span_titulo: bool = False
        self._em_link_titulo: bool = False
        self._href: str = ""
        self._titulo: list = []

    @staticmethod
    def _tem_classe(attrs, nome: str) -> bool:
        classes = (dict(attrs).get("class") or "").split()
        return nome in classes

    def handle_starttag(self, tag: str, attrs):
        if tag == "span":
            if self._tem_classe(attrs, "news-date-time"):
                self._em_data = True
                self._data_atual = ""
            elif self._tem_classe(attrs, "news-title"):
                self._em_span_titulo = True
        elif tag == "a" and self._em_span_titulo and self._tem_classe(attrs, "news-title"):
            self._em_link_titulo = True
            self._href = dict(attrs).get("href") or ""
            self._titulo = []

    def handle_data(self, data: str):
        if self._em_data:
            self._data_atual += data
        elif self._em_link_titulo:
            self._titulo.append(data)

    def handle_endtag(self, tag: str):
        if tag == "span":
            self._em_data = False
            self._em_span_titulo = False
        elif tag == "a" and self._em_link_titulo:
            self._em_link_titulo = False
            titulo = _limpar_texto("".join(self._titulo))
            # O portal trunca o título na listagem com " ..."; o link leva ao texto completo.
            titulo = re.sub(r"\s*\.{2,}\s*$", "", titulo).strip()
            link = _url_segura(urljoin(FVS_BASE, self._href))
            if titulo and link:
                self.noticias.append(
                    Noticia(
                        titulo=titulo,
                        link=link,
                        resumo="",
                        data=_parse_data_portugues(self._data_atual),
                        fonte="FVS-RCP",
                        regiao="Amazonas",
                    )
                )
            self._href = ""
            self._titulo = []


def buscar_fvs() -> tuple[List[Noticia], StatusFonte]:
    """Lê as primeiras páginas de /noticias do portal FVS-RCP."""
    noticias: List[Noticia] = []
    vistos = set()
    try:
        for pagina in range(1, FVS_PAGINAS + 1):
            url = FVS_NOTICIAS if pagina == 1 else f"{FVS_NOTICIAS}?page={pagina}"
            bruto = _baixar_url(url)
            texto = bruto.decode("utf-8", errors="replace")
            parser = _ParserNoticiasFVS()
            parser.feed(texto)
            parser.close()
            if not parser.noticias:
                break
            for n in parser.noticias:
                if n.link not in vistos:
                    vistos.add(n.link)
                    noticias.append(n)
            if len(noticias) >= MAX_POR_FONTE * FVS_PAGINAS:
                break
        return noticias, StatusFonte(
            nome="FVS-RCP", regiao="Amazonas", url=FVS_NOTICIAS,
            ok=True, quantidade=len(noticias),
        )
    except HTTPError as e:
        return [], StatusFonte(
            nome="FVS-RCP", regiao="Amazonas", url=FVS_NOTICIAS,
            ok=False, erro=f"HTTP {e.code}",
        )
    except URLError as e:
        return [], StatusFonte(
            nome="FVS-RCP", regiao="Amazonas", url=FVS_NOTICIAS,
            ok=False, erro=f"Erro de conexão: {e.reason}",
        )
    except Exception as e:
        return [], StatusFonte(
            nome="FVS-RCP", regiao="Amazonas", url=FVS_NOTICIAS,
            ok=False, erro=f"{type(e).__name__}: {e}",
        )


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
_cache_lock = threading.Lock()
_cache: dict = {"ts": 0.0, "noticias": [], "brutas": [], "status": []}


def obter_noticias(forcar: bool = False):
    agora = time.time()
    with _cache_lock:
        if not forcar and _cache["noticias"] and (agora - _cache["ts"] < CACHE_TTL_SECONDS):
            return list(_cache["noticias"]), list(_cache["status"]), _cache["ts"]

    brutas: List[Noticia] = []
    status: List[StatusFonte] = []

    with ThreadPoolExecutor(max_workers=8) as ex:
        futuros = [ex.submit(buscar_fonte, r, n, u) for (r, n, u) in FONTES]
        futuros.append(ex.submit(buscar_fvs))
        for fut in as_completed(futuros):
            itens, st = fut.result()
            brutas.extend(itens)
            status.append(st)

    noticias = [n for n in brutas if _eh_saude(n)]
    chave_ordenacao = lambda n: (n.data is not None, n.data_ts)
    noticias.sort(key=chave_ordenacao, reverse=True)
    brutas.sort(key=chave_ordenacao, reverse=True)

    contagem = Counter((n.regiao, n.fonte) for n in noticias)
    for s in status:
        if s.ok:
            s.quantidade = contagem.get((s.regiao, s.nome), 0)
    status.sort(key=lambda s: (s.regiao, s.nome.lower()))

    with _cache_lock:
        _cache["ts"] = agora
        _cache["noticias"] = noticias
        _cache["brutas"] = brutas
        _cache["status"] = status

    return list(noticias), list(status), agora


def obter_todas():
    """Retorna todas as notícias brutas do cache (escape 'Mostrar todas')."""
    with _cache_lock:
        return (
            list(_cache.get("brutas") or _cache["noticias"]),
            list(_cache["status"]),
            _cache["ts"],
        )


# ---------------------------------------------------------------------------
# Log mínimo de acesso (sem IP; retenção de 90 dias)
# ---------------------------------------------------------------------------
_log_lock = threading.Lock()


def _limpar_log(agora: Optional[datetime] = None) -> None:
    """Remove do arquivo de log tudo o que tem mais de 90 dias."""
    if not os.path.exists(LOG_ARQUIVO):
        return
    agora = agora or datetime.now().astimezone()
    corte = agora - timedelta(days=LOG_RETENCAO_DIAS)
    mantidos = []
    with open(LOG_ARQUIVO, "r", encoding="utf-8", errors="replace") as f:
        for linha in f:
            try:
                ts = datetime.fromisoformat(linha.split(" | ", 1)[0])
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=agora.tzinfo)
                if ts >= corte:
                    mantidos.append(linha)
            except Exception:
                # Linha ilegível é descartada
                continue
    with open(LOG_ARQUIVO, "w", encoding="utf-8") as f:
        f.writelines(mantidos)


def registrar_acesso(caminho: str, status: int) -> None:
    if not LOG_ACESSO:
        return
    agora = datetime.now().astimezone()
    linha = f"{agora.isoformat(timespec='seconds')} | {caminho[:120]} | {status}\n"
    with _log_lock:
        try:
            _limpar_log(agora)
            with open(LOG_ARQUIVO, "a", encoding="utf-8") as f:
                f.write(linha)
        except Exception:
            # Falha de log nunca derruba o site
            pass


def _rede_permitida(endereco: str) -> bool:
    try:
        ip = ipaddress.ip_address(endereco)
        return any(ip in rede for rede in _REDES_PERMITIDAS)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Renderização HTML
# ---------------------------------------------------------------------------
def _esc(valor: object) -> str:
    return html.escape("" if valor is None else str(valor), quote=True)


def _formatar_ts(ts: float) -> str:
    if not ts:
        return "-"
    return datetime.fromtimestamp(ts).astimezone().strftime("%d/%m/%Y às %H:%M:%S")


def renderizar_pagina(noticias: List[Noticia], status: List[StatusFonte],
                      atualizado_em: float, regiao_filtro: str, busca: str,
                      mostrar_todas: bool = False, fonte_filtro: str = "") -> str:
    total = len(noticias)
    total_am = sum(1 for n in noticias if n.regiao == "Amazonas")
    total_br = sum(1 for n in noticias if n.regiao == "Brasil")
    total_fvs = sum(1 for n in noticias if n.fonte == "FVS-RCP")
    fontes_ok = sum(1 for s in status if s.ok)
    fontes_total = len(status)

    filtradas = noticias
    if fonte_filtro == "FVS-RCP":
        filtradas = [n for n in filtradas if n.fonte == "FVS-RCP"]
    elif regiao_filtro in ("Amazonas", "Brasil"):
        filtradas = [n for n in filtradas if n.regiao == regiao_filtro]
    if busca:
        b = _normalizar(busca)
        filtradas = [
            n for n in filtradas
            if b in _normalizar(n.titulo + " " + n.resumo + " " + n.fonte)
        ]

    def montar_query(regiao: str = "", q: str = "", tudo: bool = False,
                     atualizar: bool = False, fonte: str = "") -> str:
        params = []
        if fonte:
            params.append("fonte=" + _esc(fonte))
        elif regiao:
            params.append("regiao=" + _esc(regiao))
        if q:
            params.append("q=" + _esc(q))
        if tudo:
            params.append("tudo=1")
        if not params:
            return "/" if not atualizar else "/atualizar"
        return ("/atualizar?" if atualizar else "/?") + "&".join(params)

    def classe_aba(valor: str) -> str:
        atual = "FVS-RCP" if fonte_filtro == "FVS-RCP" else (
            regiao_filtro if regiao_filtro in ("Amazonas", "Brasil") else ""
        )
        return "aba ativa" if atual == valor else "aba"

    cards = []
    for n in filtradas:
        resumo_html = f'<p class="resumo">{_esc(n.resumo)}</p>' if n.resumo else ""
        regiao_classe = (
            "tag-fvs" if n.fonte == "FVS-RCP"
            else ("tag-am" if n.regiao == "Amazonas" else "tag-br")
        )
        card_classe = "card card-fvs" if n.fonte == "FVS-RCP" else "card"
        href = _url_segura(n.link)
        if href:
            titulo_html = (
                f'<a href="{_esc(href)}" target="_blank" rel="noopener noreferrer">'
                f'{_esc(n.titulo)}</a>'
            )
            acoes_html = (
                f'<a class="ler" href="{_esc(href)}" target="_blank" '
                f'rel="noopener noreferrer">Ler notícia completa →</a>'
            )
        else:
            # Link inválido nunca vira href na página
            titulo_html = _esc(n.titulo)
            acoes_html = '<span class="data">Link indisponível</span>'
        cards.append(f"""
        <article class="{card_classe}">
          <div class="meta">
            <span class="tag {regiao_classe}">{_esc(n.regiao)}</span>
            <span class="fonte">{_esc(n.fonte)}</span>
            <span class="data">{_esc(n.data_texto)}</span>
          </div>
          <h2 class="titulo">{titulo_html}</h2>
          {resumo_html}
          <div class="acoes">{acoes_html}</div>
        </article>
        """)

    if not cards:
        cards.append("""
        <div class="vazio">
          <strong>Nenhuma notícia encontrada.</strong>
          <p>Tente outro filtro, limpe a busca ou clique em «Atualizar agora». Algumas fontes podem estar temporariamente indisponíveis.</p>
        </div>
        """)

    status_linhas = []
    for s in status:
        cls = "ok" if s.ok else "erro"
        detalhe = f"{s.quantidade} notícia(s) relevante(s)" if s.ok else _esc(s.erro)
        status_linhas.append(
            f'<li class="{cls}"><span class="st-nome">{_esc(s.nome)}</span>'
            f'<span class="st-regiao">{_esc(s.regiao)}</span>'
            f'<span class="st-det">{detalhe}</span></li>'
        )

    atualizar_href = montar_query(
        regiao_filtro, busca, mostrar_todas, atualizar=True, fonte=fonte_filtro
    )
    alternar_filtro_href = montar_query(
        regiao_filtro, busca, not mostrar_todas, fonte=fonte_filtro
    )
    limpar_busca_href = montar_query(
        regiao_filtro, "", mostrar_todas, fonte=fonte_filtro
    )
    texto_alternar = "Somente saúde" if mostrar_todas else "Mostrar todas"
    atalhos_html = "".join(
        f'<a class="atalho" href="{_esc(_url_segura(url))}" '
        f'target="_blank" rel="noopener noreferrer">{_esc(rotulo)} ↗</a>'
        for rotulo, url in ATALHOS_FVS
        if _url_segura(url)
    )

    return f"""<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Monitor de Notícias em Saúde | CIEVS</title>
  <style>
    :root {{
      --bg: #f2f7f3;
      --card: #ffffff;
      --ink: #162636;
      --muted: #526577;
      --line: #d3e3d8;
      --brand: #197240;
      --brand2: #0CA959;
      --am: #0f766e;
      --br: #1d4ed8;
      --fvs: #0CA959;
      --danger: #b91c1c;
      --ok: #166534;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: "Segoe UI", Arial, Helvetica, sans-serif;
      background: var(--bg);
      color: var(--ink);
      line-height: 1.45;
      font-size: 16px;
    }}
    body.parede {{ font-size: 20px; }}
    body.parede .titulo {{ font-size: 28px; }}
    body.parede .resumo {{ font-size: 19px; }}
    body.parede .topo h1 {{ font-size: 40px; }}
    body.parede .painel {{ font-size: 16px; }}
    .topo {{
      background: linear-gradient(115deg, #197240 0%, #0CA959 100%);
      color: #fff;
      padding: 26px 20px 22px;
      border-bottom: 5px solid #125530;
    }}
    .topo-inner {{
      max-width: 1500px;
      margin: 0 auto;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px 24px;
    }}
    .topo h1 {{
      margin: 0 0 4px;
      font-size: 34px;
      font-weight: 700;
      letter-spacing: 0.2px;
    }}
    .topo p {{
      margin: 0;
      opacity: 0.96;
      font-size: 16px;
    }}
    .selo {{
      border: 1px solid rgba(255,255,255,0.65);
      border-radius: 13px;
      padding: 8px 16px;
      font-weight: 700;
      font-size: 14px;
      letter-spacing: 0.5px;
      text-transform: uppercase;
      background: rgba(255,255,255,0.14);
    }}
    .atalhos {{
      background: #fff;
      border-bottom: 1px solid var(--line);
      padding: 12px 20px;
    }}
    .atalhos-inner {{
      max-width: 1500px;
      margin: 0 auto;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px 12px;
      font-size: 14px;
    }}
    .atalhos-rotulo {{
      font-weight: 700;
      color: var(--brand);
      text-transform: uppercase;
      letter-spacing: 0.4px;
      font-size: 12px;
      margin-right: 4px;
    }}
    .atalho {{
      display: inline-block;
      padding: 6px 12px;
      border: 1px solid #bfe0c9;
      border-radius: 6px;
      background: #f2faf4;
      color: var(--brand);
      text-decoration: none;
      font-weight: 600;
    }}
    .atalho:hover {{ background: #e3f5e8; border-color: var(--brand2); }}
    .container {{
      max-width: 1500px;
      margin: 0 auto;
      padding: 20px;
    }}
    .controles {{
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      align-items: center;
      justify-content: space-between;
      margin-bottom: 16px;
    }}
    .abas {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    .aba {{
      display: inline-block;
      padding: 10px 18px;
      border-radius: 6px;
      border: 1px solid var(--line);
      background: #fff;
      color: var(--ink);
      text-decoration: none;
      font-size: 15px;
      font-weight: 600;
    }}
    .aba:hover {{ border-color: #9fb3c8; }}
    .aba.ativa {{
      background: var(--brand);
      color: #fff;
      border-color: var(--brand);
    }}
    .busca {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }}
    .busca form {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }}
    .busca input[type="text"] {{
      padding: 10px 14px;
      border: 1px solid #b9c7d6;
      border-radius: 6px;
      min-width: 280px;
      font-size: 15px;
      background: #fff;
      color: var(--ink);
    }}
    .busca button, .btn-atualizar, .btn-modo {{
      padding: 10px 16px;
      border: 0;
      border-radius: 6px;
      background: var(--brand2);
      color: #fff;
      font-size: 14px;
      font-weight: 600;
      cursor: pointer;
      text-decoration: none;
      display: inline-block;
      font-family: inherit;
    }}
    .btn-modo {{ background: #3f4f5f; }}
    .busca button:hover, .btn-atualizar:hover, .btn-modo:hover {{ filter: brightness(0.94); }}
    .btn-limpar {{
      padding: 10px 12px;
      color: var(--muted);
      font-size: 14px;
      text-decoration: none;
      font-weight: 600;
    }}
    .btn-limpar:hover {{ color: var(--brand2); text-decoration: underline; }}
    .resumo-bar {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px 18px;
      align-items: center;
      background: #fff;
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 13px 16px;
      margin-bottom: 18px;
      font-size: 14px;
      color: var(--muted);
    }}
    .resumo-bar strong {{ color: var(--ink); }}
    .resumo-bar .spacer {{ margin-left: auto; }}
    .layout {{
      display: grid;
      grid-template-columns: minmax(0, 1fr) 350px;
      gap: 20px;
      align-items: start;
    }}
    .lista {{ display: flex; flex-direction: column; gap: 14px; }}
    .card {{
      background: var(--card);
      border: 1px solid var(--line);
      border-left: 5px solid var(--brand);
      border-radius: 8px;
      padding: 18px 20px;
    }}
    .meta {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px 12px;
      align-items: center;
      margin-bottom: 8px;
      font-size: 13px;
    }}
    .tag {{
      display: inline-block;
      padding: 4px 9px;
      border-radius: 4px;
      color: #fff;
      font-weight: 700;
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.4px;
    }}
    .tag-fvs {{ background: var(--fvs); }}
    .tag-am {{ background: var(--am); }}
    .tag-br {{ background: var(--br); }}
    .card-fvs {{ border-left-color: var(--fvs); }}
    .fonte {{ color: var(--ink); font-weight: 700; }}
    .data {{ color: var(--muted); }}
    .titulo {{
      margin: 0 0 8px;
      font-size: 23px;
      line-height: 1.3;
    }}
    .titulo a {{ color: #122f4d; text-decoration: none; }}
    .titulo a:hover {{ text-decoration: underline; color: var(--brand2); }}
    .resumo {{ margin: 0 0 10px; color: #3a4b5c; font-size: 15px; }}
    .acoes .ler {{
      color: var(--brand2);
      font-size: 14px;
      font-weight: 700;
      text-decoration: none;
    }}
    .acoes .ler:hover {{ text-decoration: underline; }}
    .painel {{
      background: #fff;
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 18px;
      position: sticky;
      top: 12px;
    }}
    .painel h3 {{ margin: 0 0 10px; font-size: 17px; color: var(--ink); }}
    .painel p {{ margin: 0 0 12px; font-size: 13px; color: var(--muted); }}
    .status-lista {{
      list-style: none;
      padding: 0;
      margin: 0;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .status-lista li {{
      border-top: 1px solid #e8eff6;
      padding-top: 10px;
      font-size: 13px;
    }}
    .status-lista li:first-child {{ border-top: 0; padding-top: 0; }}
    .st-nome {{ display: block; font-weight: 700; color: var(--ink); margin-bottom: 2px; }}
    .st-regiao {{ display: inline-block; margin-right: 8px; color: var(--muted); }}
    .st-det {{ color: var(--muted); }}
    .status-lista li.ok .st-det {{ color: var(--ok); font-weight: 600; }}
    .status-lista li.erro .st-det {{ color: var(--danger); font-weight: 600; }}
    .vazio {{
      background: #fff;
      border: 1px dashed #b9c7d6;
      border-radius: 8px;
      padding: 30px 24px;
      color: var(--muted);
    }}
    .vazio strong {{ display: block; color: var(--ink); margin-bottom: 6px; font-size: 18px; }}
    .rodape {{
      margin-top: 26px;
      padding: 18px 10px;
      border-top: 1px solid var(--line);
      font-size: 13px;
      color: var(--muted);
      text-align: center;
      line-height: 1.6;
    }}
    .rodape strong {{ color: var(--ink); }}
    @media (max-width: 1000px) {{
      .layout {{ grid-template-columns: 1fr; }}
      .painel {{ position: static; }}
    }}
    @media (max-width: 640px) {{
      .topo h1 {{ font-size: 26px; }}
      .titulo {{ font-size: 19px; }}
      .busca input[type="text"] {{ min-width: 0; width: 100%; }}
      .busca, .busca form {{ width: 100%; }}
    }}
  </style>
</head>
<body>
  <header class="topo">
    <div class="topo-inner">
      <div>
        <h1>Vigilância em Saúde — Painel CIEVS</h1>
        <p>Fundação de Vigilância em Saúde do Amazonas · Dra. Rosemary Costa Pinto · Base: <a href="{_esc(FVS_BASE)}" target="_blank" rel="noopener noreferrer" style="color:#fff;text-decoration:underline">fvs.am.gov.br</a></p>
      </div>
      <div class="selo">FVS-RCP · CIEVS</div>
    </div>
  </header>

  <div class="atalhos">
    <div class="atalhos-inner">
      <span class="atalhos-rotulo">Portal FVS-RCP</span>
      {atalhos_html}
    </div>
  </div>

  <div class="container">
    <div class="controles">
      <nav class="abas" aria-label="Filtro de notícias">
        <a class="{classe_aba('')}" href="{montar_query('', busca, mostrar_todas)}">Todas</a>
        <a class="{classe_aba('FVS-RCP')}" href="{montar_query('', busca, mostrar_todas, fonte='FVS-RCP')}">FVS-RCP ({total_fvs})</a>
        <a class="{classe_aba('Amazonas')}" href="{montar_query('Amazonas', busca, mostrar_todas)}">Amazonas</a>
        <a class="{classe_aba('Brasil')}" href="{montar_query('Brasil', busca, mostrar_todas)}">Brasil</a>
      </nav>

      <div class="busca">
        <form method="get" action="/">
          {"<input type='hidden' name='fonte' value='FVS-RCP'>" if fonte_filtro == 'FVS-RCP' else "<input type='hidden' name='regiao' value='" + _esc(regiao_filtro) + "'>"}
          {"<input type='hidden' name='tudo' value='1'>" if mostrar_todas else ""}
          <input type="text" name="q" value="{_esc(busca)}" placeholder="Buscar por palavra-chave...">
          <button type="submit">Buscar</button>
          {"<a class='btn-limpar' href='" + limpar_busca_href + "'>Limpar busca</a>" if busca else ""}
        </form>
        <button type="button" class="btn-modo" id="btnModo" title="Aumentar letras para tela de parede">Tela de parede</button>
      </div>
    </div>

    <div class="resumo-bar">
      <span><strong>{len(filtradas)}</strong> notícia(s) exibida(s)</span>
      <span>Total carregado: <strong>{total}</strong> (FVS-RCP: {total_fvs} | Amazonas: {total_am} | Brasil: {total_br})</span>
      <span>Fontes: <strong>{fontes_ok}/{fontes_total}</strong> com leitura OK</span>
      <span class="spacer">Atualizado em: <strong>{_esc(_formatar_ts(atualizado_em))}</strong></span>
      <a class="btn-limpar" href="{alternar_filtro_href}">{texto_alternar}</a>
      <a class="btn-atualizar" href="{atualizar_href}">Atualizar agora</a>
    </div>

    <div class="layout">
      <main class="lista">
        {''.join(cards)}
      </main>

      <aside class="painel">
        <h3>Fontes monitoradas</h3>
        <p>Base: notícias oficiais da <strong>FVS-RCP</strong> (portal fvs.am.gov.br). Complemento: fontes RSS de saúde. Nas fontes gerais, só entram matérias com termo de saúde no título ou resumo; use «Mostrar todas» como escape.</p>
        <ul class="status-lista">
          {''.join(status_linhas) if status_linhas else '<li><span class="st-det">Nenhuma fonte configurada.</span></li>'}
        </ul>
      </aside>
    </div>

    <footer class="rodape">
      <strong>CIEVS — Centro de Informações Estratégicas em Vigilância em Saúde</strong><br>
      Painel de apoio à vigilância em saúde, com base no portal da FVS-RCP/AM e em fontes públicas de notícias. Conteúdos de responsabilidade das respectivas fontes.<br>
      Uso exclusivo na rede interna — sem exposição à internet. Atualização automática a cada 10 minutos.<br>
      <a class="btn-limpar" href="/privacidade">Privacidade e LGPD</a>
    </footer>
  </div>

  <script>
    (function () {{
      var btn = document.getElementById('btnModo');
      try {{
        if (localStorage.getItem('cievs_parede') === '1') document.body.classList.add('parede');
      }} catch (e) {{}}
      btn.addEventListener('click', function () {{
        var ativo = document.body.classList.toggle('parede');
        try {{ localStorage.setItem('cievs_parede', ativo ? '1' : '0'); }} catch (e) {{}}
        btn.textContent = ativo ? 'Sair da tela de parede' : 'Tela de parede';
      }});
      if (document.body.classList.contains('parede')) btn.textContent = 'Sair da tela de parede';
      setTimeout(function () {{ location.reload(); }}, {ATUALIZACAO_AUTOMATICA_MS});
    }})();
  </script>
</body>
</html>"""


def renderizar_privacidade() -> str:
    if EMAIL_ENCARREGADO_FVS.strip():
        email = EMAIL_ENCARREGADO_FVS.strip()
        contato = f'<a href="mailto:{_esc(email)}">{_esc(email)}</a>'
    else:
        contato = (
            '<strong>[PREENCHER: e-mail do encarregado de dados da FVS]</strong>'
        )

    return f"""<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Privacidade e LGPD | Monitor CIEVS</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: "Segoe UI", Arial, Helvetica, sans-serif;
      background: #eef3f8;
      color: #162636;
      line-height: 1.6;
      font-size: 16px;
    }}
    .topo {{
      background: linear-gradient(115deg, #197240 0%, #0CA959 100%);
      color: #fff;
      padding: 24px 20px;
      border-bottom: 5px solid #125530;
    }}
    .topo-inner {{
      max-width: 980px;
      margin: 0 auto;
      display: flex;
      flex-wrap: wrap;
      gap: 10px 20px;
      align-items: center;
      justify-content: space-between;
    }}
    .topo h1 {{ margin: 0; font-size: 30px; }}
    .selo {{
      border: 1px solid rgba(255,255,255,0.65);
      border-radius: 6px;
      padding: 6px 12px;
      font-weight: 700;
      font-size: 13px;
      text-transform: uppercase;
    }}
    .container {{ max-width: 980px; margin: 0 auto; padding: 24px 20px 40px; }}
    .card {{
      background: #fff;
      border: 1px solid #d3e3d8;
      border-left: 5px solid #197240;
      border-radius: 8px;
      padding: 24px 28px;
      margin-bottom: 18px;
    }}
    h2 {{ margin: 0 0 10px; font-size: 21px; color: #197240; }}
    h3 {{ margin: 18px 0 6px; font-size: 17px; }}
    p, li {{ color: #3a4b5c; }}
    ul {{ margin: 8px 0 0; padding-left: 22px; }}
    li {{ margin-bottom: 6px; }}
    .aviso {{
      background: #fff8e6;
      border: 1px solid #e6c667;
      border-radius: 6px;
      padding: 14px 16px;
      margin-top: 10px;
    }}
    a {{ color: #0a5a86; font-weight: 600; }}
    .voltar {{
      display: inline-block;
      margin-bottom: 16px;
      padding: 10px 16px;
      background: #197240;
      color: #fff;
      border-radius: 6px;
      text-decoration: none;
    }}
    .rodape {{
      text-align: center;
      font-size: 13px;
      color: #526577;
      border-top: 1px solid #d3dfeb;
      padding-top: 18px;
    }}
  </style>
</head>
<body>
  <header class="topo">
    <div class="topo-inner">
      <h1>Privacidade e LGPD</h1>
      <div class="selo">CIEVS</div>
    </div>
  </header>

  <div class="container">
    <a class="voltar" href="/">← Voltar ao monitor</a>

    <section class="card">
      <h2>O que este site faz</h2>
      <p>Este painel tem como base o portal oficial da <strong>Fundação de Vigilância em Saúde do Amazonas – Dra. Rosemary Costa Pinto (FVS-RCP)</strong> (<a href="{_esc(FVS_BASE)}" target="_blank" rel="noopener noreferrer">fvs.am.gov.br</a>), de onde lê as notícias publicadas em <code>/noticias</code> e oferece atalhos para Painéis de Dados, Boletins Epidemiológicos e a Revista Vigilância em Pauta. Complementa com manchetes, resumos e links de fontes públicas (Ministério da Saúde, Agência Brasil, G1 e Portal Amazonas), para apoio à vigilância em saúde pelo CIEVS.</p>
      <p>Cada notícia é exibida apenas com <strong>título, resumo, nome da fonte, região, data e link para a matéria original</strong>. Nenhum conteúdo integral é copiado ou republicado.</p>
    </section>

    <section class="card">
      <h2>Coleta de dados e rastreamento</h2>
      <ul>
        <li><strong>Não há cadastro, login obrigatório nem coleta de dados pessoais</strong> de quem acessa o site. A senha de acesso é opcional e, quando ativada, é uma senha compartilhada de uso institucional, não um cadastro de usuário.</li>
        <li><strong>Não são usados cookies de rastreamento, analytics, pixels nem scripts de terceiros.</strong> Todos os recursos da página (estilo e funcionalidade) são servidos pelo próprio servidor local.</li>
        <li>A preferência «Tela de parede» fica salva apenas no armazenamento local do navegador do equipamento e não é enviada ao servidor.</li>
        <li><strong>Log de acesso mínimo:</strong> são registrados apenas data/hora, rota acessada e código de status. <strong>Não são registrados endereço IP, usuário, agente de navegador nem referenciador</strong>, pois endereço IP é considerado dado pessoal pela LGPD.</li>
        <li>O arquivo de log é <strong>apagado automaticamente após 90 dias</strong>, inclusive a cada gravação e na inicialização do serviço.</li>
      </ul>
    </section>

    <section class="card">
      <h2>Base legal e finalidade</h2>
      <p>Tratamento de natureza pública e institucional (Lei nº 13.709/2018 – LGPD, art. 7º, incisos II e III), voltado exclusivamente ao acompanhamento de notícias de interesse da vigilância em saúde, sem perfilamento, decisões automatizadas ou compartilhamento com terceiros.</p>
      <p>O serviço opera somente na rede interna, sem exposição à internet, e não realiza redirecionamento de porta no roteador.</p>
    </section>

    <section class="card">
      <h2>Direitos de quem acessa (LGPD, art. 18)</h2>
      <p>Como não há coleta de dados pessoais identificáveis, não existe base de titulares cadastrados. Ainda assim, qualquer pessoa pode exercer seus direitos quanto a eventual tratamento de dados:</p>
      <ul>
        <li>Confirmação da existência de tratamento;</li>
        <li>Acesso aos dados;</li>
        <li>Correção de dados incompletos, inexatos ou desatualizados;</li>
        <li>Anonimização, bloqueio ou eliminação de dados desnecessários ou tratados em desconformidade;</li>
        <li>Portabilidade dos dados, quando aplicável;</li>
        <li>Informação sobre compartilhamento e sobre a possibilidade de não fornecer consentimento;</li>
        <li>Revogação de consentimento, se algum vier a existir;</li>
        <li>Apresentação de reclamação à Autoridade Nacional de Proteção de Dados (ANPD).</li>
      </ul>
    </section>

    <section class="card">
      <h2>Encarregado de dados (DPO) e contato</h2>
      <p>Para questões sobre privacidade ou para exercer os direitos acima, encaminhar solicitação ao encarregado de dados da FVS:</p>
      <div class="aviso">{contato}</div>
    </section>

    <div class="rodape">
      <strong>CIEVS — Centro de Informações Estratégicas em Vigilância em Saúde</strong><br>
      Aviso de Privacidade e LGPD · Uso exclusivo na rede interna · Sem exposição à internet.
    </div>
  </div>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Servidor HTTP
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    # Não divulga versão do Python nem permite debug/interactive traceback.
    server_version = "SiteCIEVS"
    sys_version = ""

    def version_string(self):
        return self.server_version

    def _cabecalhos_seguranca(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Object-Src", "none")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "form-action 'self'; frame-ancestors 'self'; base-uri 'self'; "
            "object-src 'none'",
        )

    def _responder_texto(self, status: int, mensagem: str, extra=None):
        corpo = mensagem.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self._cabecalhos_seguranca()
        if extra:
            for chave, valor in extra.items():
                self.send_header(chave, valor)
        self.end_headers()
        self.wfile.write(corpo)

    def _responder_html(self, pagina: str):
        corpo = pagina.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self._cabecalhos_seguranca()
        self.end_headers()
        self.wfile.write(corpo)

    def _senha_ok(self) -> bool:
        if not SENHA_ACESSO:
            return True
        cabecalho = self.headers.get("Authorization") or ""
        if not cabecalho.startswith("Basic "):
            return False
        try:
            decodificado = base64.b64decode(
                cabecalho[6:].strip(), validate=True
            ).decode("utf-8")
            _, senha = decodificado.split(":", 1)
        except Exception:
            return False
        return hmac.compare_digest(senha, SENHA_ACESSO)

    def do_GET(self):  # noqa: N802 (nome exigido pela stdlib)
        parsed = urlparse(self.path)
        caminho = parsed.path
        origem = self.client_address[0] if self.client_address else ""

        # 1. Somente rede interna (camada de aplicação, além do firewall)
        if not _rede_permitida(origem):
            registrar_acesso(caminho, 403)
            self._responder_texto(403, "Acesso permitido apenas na rede interna.")
            return

        # 2. Senha opcional (desligada por padrão)
        if not self._senha_ok():
            registrar_acesso(caminho, 401)
            self._responder_texto(
                401,
                "Acesso restrito. Informe a senha institucional.",
                {"WWW-Authenticate": 'Basic realm="Site_CIEVS", charset="UTF-8"'},
            )
            return

        try:
            qs = parse_qs(parsed.query)
            regiao = (qs.get("regiao", [""])[0] or "").strip()
            busca = (qs.get("q", [""])[0] or "").strip()
            mostrar_todas = (qs.get("tudo", [""])[0] or "").strip() == "1"
            fonte_filtro = "FVS-RCP" if (qs.get("fonte", [""])[0] or "").strip() == "FVS-RCP" else ""

            # Rotas permitidas — nenhum arquivo do disco é servido
            if caminho == "/favicon.ico":
                registrar_acesso(caminho, 204)
                self.send_response(204)
                self._cabecalhos_seguranca()
                self.end_headers()
                return

            if caminho == "/privacidade":
                registrar_acesso(caminho, 200)
                self._responder_html(renderizar_privacidade())
                return

            if caminho == "/atualizar":
                obter_noticias(forcar=True)
                params = []
                if fonte_filtro:
                    params.append("fonte=FVS-RCP")
                elif regiao:
                    params.append("regiao=" + _esc(regiao))
                if busca:
                    params.append("q=" + _esc(busca))
                if mostrar_todas:
                    params.append("tudo=1")
                destino = "/?" + "&".join(params) if params else "/"
                registrar_acesso(caminho, 302)
                self.send_response(302)
                self.send_header("Location", destino)
                self._cabecalhos_seguranca()
                self.end_headers()
                return

            if caminho not in ("/", ""):
                registrar_acesso(caminho, 404)
                self._responder_texto(404, "Página não encontrada.")
                return

            obter_noticias()
            noticias, status, atualizado_em = (
                obter_todas() if mostrar_todas else obter_noticias()
            )
            pagina = renderizar_pagina(
                noticias, status, atualizado_em, regiao, busca, mostrar_todas,
                fonte_filtro
            )
            registrar_acesso(caminho or "/", 200)
            self._responder_html(pagina)
        except Exception:
            # Sem modo debug / sem detalhes de erro para o cliente
            traceback.print_exc()
            registrar_acesso(caminho, 500)
            try:
                self._responder_texto(500, "Erro interno. Tente novamente.")
            except Exception:
                pass

    def log_message(self, fmt, *args):  # noqa: A003
        # Log de servidor desligado: o único registro é o mínimo em acesso.log
        return


def _porta_disponivel(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) != 0


def escolher_porta(host: str, preferida: int) -> int:
    if _porta_disponivel(host, preferida):
        return preferida
    for p in range(preferida + 1, preferida + 20):
        if _porta_disponivel(host, p):
            return p
    return preferida


def _ip_local() -> str:
    """IPv4 da interface usada para sair da máquina (rede interna)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
    except Exception:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
            return ip
    except Exception:
        pass
    return ""


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    porta = escolher_porta(HOST, PORT)
    url_local = f"http://127.0.0.1:{porta}/"
    ip_lan = _ip_local()
    url_rede = f"http://{ip_lan}:{porta}/" if ip_lan else ""

    print("=" * 68)
    print("  Site_CIEVS - Monitor de Notícias em Saúde (CIEVS)")
    print("=" * 68)
    print(f"  Neste computador          : {url_local}")
    if url_rede:
        print(f"  Na rede interna (equipe)  : {url_rede}")
    else:
        print("  Na rede interna (equipe)  : IP local não detectado")
    print(f"  Escuta em                 : {HOST}:{porta}")
    print(f"  Fontes configuradas       : {len(FONTES)}")
    print("  Rede permitida           : " + REDE_PERMITIDA)
    print("  Senha de acesso          : " + ("ATIVADA" if SENHA_ACESSO else "desligada"))
    print(f"  Log mínimo (sem IP)      : {'ativo' if LOG_ACESSO else 'desativado'} (apaga após {LOG_RETENCAO_DIAS} dias)")
    print("  Página de privacidade    : " + url_local.rstrip("/") + "/privacidade")
    print("  Acesso restrito à rede interna — sem exposição à internet.")
    print("  Se outros PCs não abrirem, liberar TCP 3000 no Firewall do Windows")
    print("  (de preferência restrito aos IPs dos computadores do CIEVS).")
    print("  Coletando notícias iniciais (pode levar alguns segundos)...")
    print("  Pressione Ctrl+C para encerrar.")
    print()

    if LOG_ACESSO:
        _limpar_log()
    obter_noticias(forcar=True)
    print("  Coleta inicial concluída. Servidor pronto.")
    print()

    server = ThreadingHTTPServer((HOST, porta), Handler)

    def abrir():
        time.sleep(1)
        try:
            webbrowser.open(url_local)
        except Exception:
            pass

    threading.Thread(target=abrir, daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Encerrando servidor...")
    finally:
        server.server_close()
        print("  Servidor encerrado.")


if __name__ == "__main__":
    main()
