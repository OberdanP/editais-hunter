import os
import re
import ssl
import smtplib
import hashlib
import xml.etree.ElementTree as ET
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import parsedate_to_datetime
from datetime import datetime
import requests
from bs4 import BeautifulSoup

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()

EMAIL_USER = os.environ.get("EMAIL_USER", "").strip()
EMAIL_PASS = os.environ.get("EMAIL_PASS", "").strip()
EMAIL_TO = os.environ.get("EMAIL_TO", "").strip()

HOJE = datetime.now().date()
ANO_MINIMO = 2026

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
    "Accept-Language": "pt-BR,pt;q=0.9"
}

MESES_PT = {
    "janeiro": 1, "fevereiro": 2, "março": 3, "marco": 3, "abril": 4,
    "maio": 5, "junho": 6, "julho": 7, "agosto": 8, "setembro": 9,
    "outubro": 10, "novembro": 11, "dezembro": 12
}

TERMOS_EDITAL = [
    "edital", "chamamento", "prêmio", "premio", "seleção pública", "selecao publica",
    "fomento", "pnab", "aldir blanc", "rouanet", "ocupação", "ocupacao",
    "festival", "bolsa", "circulação", "circulacao", "credenciamento", "profice", "fac rs", "procultura"
]

CIDADES_SC = [
    "gaspar", "blumenau", "itajaí", "itajai", "brusque", "balneário camboriú",
    "balneario camboriu", "timbó", "timbo", "indaial", "pomerode", "navegantes",
    "ilhota", "camboriú", "florianópolis", "florianopolis", "joinville", "chapecó", "criciúma", "lages"
]

CIDADES_PR = [
    "curitiba", "londrina", "maringá", "maringa", "ponta grossa", "cascavel",
    "são josé dos pinhais", "foz do iguaçu", "colombo", "guarapuava"
]

CIDADES_RS = [
    "porto alegre", "caxias do sul", "pelotas", "canoas", "santa maria",
    "gravataí", "viamão", "novo hamburgo", "são leopoldo", "passo fundo"
]


def gerar_chave(texto: str) -> str:
    return hashlib.md5(texto.strip().lower().encode("utf-8")).hexdigest()[:16]


def eh_edital_vigente(titulo: str, texto: str, prazo_iso, pub_ano=None) -> bool:
    base = f"{titulo} {texto[:2000]}".lower()

    bloqueados = [
        "como escrever", "dicas para", "o que é", "entenda como", "guia completo",
        "resultado final", "homologação", "homologacao", "errata", "ata de reunião",
        "lista de habilitados", "lista de inscritos", "prestação de contas"
    ]
    if any(b in titulo.lower() for b in bloqueados):
        return False

    if not any(t in base for t in TERMOS_EDITAL):
        return False

    if prazo_iso:
        try:
            dt_prazo = datetime.strptime(prazo_iso, "%Y-%m-%d").date()
            return dt_prazo >= HOJE
        except ValueError:
            pass

    anos_antigos = [str(a) for a in range(2018, ANO_MINIMO)]
    if any(ant in base for ant in anos_antigos):
        return False

    if any(v in base for v in ["2026", "2027"]):
        return True
    if pub_ano and pub_ano >= ANO_MINIMO:
        return True

    return False


def limpar_nome_edital(titulo: str) -> str:
    t = re.sub(r"\s+", " ", titulo).strip()
    prefixos = [
        r"^(estão\s+)?abertas\s+(as\s+)?inscrições\s+(para\s+(o|a|os|as)?\s*)?",
        r"^inscrições\s+abertas\s+(para\s+(o|a|os|as)?\s*)?",
        r"^(saiu|confira|veja|conheça|lançado|publicado)\s+(o|a|os|as)?\s*",
        r"^(governo|prefeitura|ministério|minc|fcc|funarte|sedac|seec)\s+(lança|abre|publica|divulga)\s+(o|a|os
