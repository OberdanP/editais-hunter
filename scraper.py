import os
import re
import ssl
import smtplib
import hashlib
import xml.etree.ElementTree as ET
from urllib.parse import quote
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta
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
    "festival", "bolsa", "circulação", "circulacao", "credenciamento",
    "elisabete anderle", "fluxo contínuo", "fluxo continuo"
]

CIDADES_SC = [
    "gaspar", "blumenau", "itajaí", "itajai", "brusque", "balneário camboriú",
    "balneario camboriu", "timbó", "timbo", "indaial", "pomerode", "navegantes",
    "ilhota", "camboriú", "florianópolis", "florianopolis", "joinville", "chapecó",
    "criciúma", "lages", "jaraguá do sul", "palhoça", "são josé", "tubarão",
    "rio do sul", "itapema", "penha", "piçarras", "tijucas", "concórdia", "caçador"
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
    limpo = re.sub(r"[^a-z0-9]", "", texto.lower())
    return hashlib.md5(limpo.encode("utf-8")).hexdigest()[:16]


def eh_edital_vigente(titulo: str, texto: str, prazo_iso, pub_ano=None) -> bool:
    tit_low = titulo.lower()
    base = f"{titulo} {texto[:2500]}".lower()

    bloqueados = [
        "como escrever", "dicas para", "o que é", "entenda como", "guia completo",
        "resultado final", "homologação", "homologacao", "ata de reunião",
        "lista de habilitados", "lista de inscritos", "prestação de contas",
        "inabilitados", "suplentes"
    ]
    if any(b in tit_low for b in bloqueados):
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
    if any(ant in tit_low for ant in anos_antigos) and not any(v in tit_low for v in ["2026", "2027"]):
        return False

    if any(v in base for v in ["2026", "2027", "fluxo contínuo", "fluxo continuo", "inscrições abertas", "inscricoes abertas"]):
        return True
    if pub_ano and pub_ano >= ANO_MINIMO:
        return True

    return False


def avaliar_elegibilidade(texto: str, escopo_forca=None, local_forca=None):
    """
    - Qualquer edital de SC (estadual ou qualquer município de SC): elegível mesmo com comprovação de residência.
    - Editais de fora de SC (Nacional, PR, RS): elegível APENAS se não exigir residência local fora de SC.
    """
    t = texto.lower()
    sem_res_explicito = any(k in t for k in [
        "sem exigência de residência", "sem comprovante de residência",
        "sem comprovação de residência", "todo o brasil", "todo território nacional"
    ])

    # 1. SANTA CATARINA (forçado pela fonte, por município de SC ou menção estadual)
    if local_forca and "- sc" in local_forca.lower():
        return escopo_forca or "Municipal", local_forca, ("Não" if sem_res_explicito else "Sim (SC)"), True

    for c in CIDADES_SC:
        if re.search(rf"\b{re.escape(c)}\b", t):
            return "Municipal", f"{c.title()} - SC", ("Não" if sem_res_explicito else "Sim (SC)"), True

    if any(k in t for k in ["santa catarina", "fcc", "elisabete anderle", "pic ", "catarinense", "mapascultura.sc", " sc ", "/sc", "-sc"]):
        return "Estadual", "Santa Catarina - SC", ("Não" if sem_res_explicito else "Sim (SC)"), True

    # 2. FORA DE SC: bloqueia se exigir residência/atuação local fora de SC
    exige_local_fora = any(k in t for k in [
        "comprovação de residência", "comprovacao de residencia", "comprovante de residência",
        "residentes no paraná", "residentes no parana", "residentes no rio grande do sul",
        "residentes no estado", "residentes no município", "residentes no municipio",
        "sediados no paraná", "sediados no parana", "sediados no rio grande do sul",
        "domiciliados no estado", "domiciliados no município", "exclusivo para residentes",
        "atuantes no paraná", "atuantes no rio grande do sul"
    ])
    if exige_local_fora:
        return None, None, None, False

    aberto_externo = sem_res_explicito or any(k in t for k in [
        "todo territorio nacional", "âmbito nacional", "ambito nacional",
        "proponentes de qualquer estado", "aberto a todo o país",
        "região sul", "regiao sul", "abrangência nacional"
    ])

    eh_pr = any(re.search(rf"\b{re.escape(c)}\b", t) for c in CIDADES_PR) or any(
        k in t for k in ["paraná", "parana", "profice", "seec-pr", "paranaense", " pr ", "/pr", "-pr"]
    )
    if eh_pr:
        if aberto_externo:
            return "Regional / PR", "Paraná - PR (Aberto)", "Não (Aberto)", True
        return None, None, None, False

    eh_rs = any(re.search(rf"\b{re.escape(c)}\b", t) for c in CIDADES_RS) or any(
        k in t for k in ["rio grande do sul", "sedac", "pró-cultura rs", "procultura rs", "fac rs", "gaúcho", "gaucho", " rs ", "/rs", "-rs"]
    )
    if eh_rs:
        if aberto_externo:
            return "Regional / RS", "Rio Grande do Sul - RS (Aberto)", "Não (Aberto)", True
        return None, None, None, False

    return "Nacional", "Brasil", "Não", True


def limpar_nome_edital(titulo: str) -> str:
    t = re.sub(r"\s+", " ", titulo).strip()
    prefixos = [
        r"^(estão\s+)?abertas\s+(as\s+)?inscrições\s+(para\s+(o|a|os|as)?\s*)?",
        r"^inscrições\s+abertas\s+(para\s+(o|a|os|as)?\s*)?",
        r"^(saiu|confira|veja|conheça|lançado|publicado)\s+(o|a|os|as)?\s*",
        r"^(governo|prefeitura|ministério|minc|fcc|funarte)\s+(lança|abre|publica|divulga)\s+(o|a|os|as)?\s*"
    ]
    for p in prefixos:
        novo = re.sub(p, "", t, flags=re.IGNORECASE).strip(" :-–—|")
        if len(novo) >= 15:
            t = novo
    return (t[0].upper() + t[1:])[:220] if t else titulo[:220]


def extrair_valor_projeto(texto: str) -> float:
    t = texto.replace("\xa0", " ")

    def converter(num_str: str, mult: str = "") -> float:
        limpo = num_str.replace(".", "").replace(",", ".")
        try:
            v = float(limpo)
            if mult and "milh" in mult.lower():
                v *= 1_000_000
            elif mult and "mil" in mult.lower():
                v *= 1_000
            return v
        except ValueError:
            return 0.0

    padrao_ind = r"(?:por\s+projeto|por\s+proposta|valor\s+individual|pr[êe]mios?\s+de|cach[êe]s?\s+de|bolsas?\s+de|apoio\s+de|valor\s+de|at[ée])\s*(?:R\$\s*)?([\d\.]+(?:,\d{2})?)\s*(milh(?:ão|ões|ao|oes)|mil(?:\s+reais)?)?"
    vals_ind = []
    for m in re.finditer(padrao_ind, t, flags=re.IGNORECASE):
        v = converter(m.group(1), m.group(2) or "")
        if 500 <= v <= 600_000:
            vals_ind.append(v)
    if vals_ind:
        return max(vals_ind)

    padrao_geral = r"(?:R\$\s*([\d\.]+(?:,\d{2})?)\s*(milh(?:ão|ões|ao|oes)|mil)?|(\d{1,3}(?:\.\d{3})*)\s+mil\s+reais)"
    vals_gerais = []
    for m in re.finditer(padrao_geral, t, flags=re.IGNORECASE):
        v = converter(m.group(1), m.group(2) or "") if m.group(1) else converter(m.group(3), "mil")
        if 500 <= v <= 500_000:
            vals_gerais.append(v)
    if vals_gerais:
        return max(vals_gerais)

    return 0.0


def extrair_prazo_inscricao(texto: str):
    t = texto.lower()
    trechos = [m.group(0) for m in re.finditer(r"(?:inscri[çc][õo]es|prazo|at[ée]|encerram|submiss[ãa]o|envio|prorrogad).{0,100}", t)]
    trechos.append(t)

    for bloco in trechos:
        datas = []
        for m_num in re.finditer(r"(\d{1,2})[/\.](\d{1,2})[/\.](202\d)", bloco):
            dia, mes, ano = map(int, m_num.groups())
            try:
                datas.append(datetime(ano, mes, dia).date())
            except ValueError:
                pass

        for m_ext in re.finditer(r"(\d{1,2})\s+de\s+([a-zç]+)\s+de\s+(202\d)", bloco):
            dia = int(m_ext.group(1))
            mes = MESES_PT.get(m_ext.group(2))
            ano = int(m_ext.group(3))
            if mes:
                try:
                    datas.append(datetime(ano, mes, dia).date())
                except ValueError:
                    pass

        if datas:
            return max(datas).strftime("%Y-%m-%d")

    return None


def extrair_tempo_execucao(texto: str) -> str:
    t = texto.lower()
    if "fluxo contínuo" in t or "fluxo continuo" in t:
        return "Fluxo contínuo"
    m = re.search(
        r"(?:execu[çc][ãa]o|realiza[çc][ãa]o|vig[êe]ncia|dura[çc][ãa]o|executar).{0,60}?(\d{1,3}\s*(?:meses|m[êe]s|dias|anos?))",
        t
    )
    return m.group(1).strip() if m else "Conforme edital"


def extrair_proponente(texto: str) -> str:
    t = texto.lower()
    if any(k in t for k in ["exclusivo para pessoa jurídica", "exclusivo para pessoa juridica", "apenas pessoa jurídica", "apenas pj", "somente pessoa jurídica", "vedada a participação de pessoa física"]):
        return "MEI / PJ" if "mei" in t else "PJ"
    if any(k in t for k in ["exclusivo para pessoa física", "exclusivo para pessoa fisica", "apenas pessoa física", "somente pessoa física", "somente pf"]):
        return "PF"

    perfis = []
    if any(k in t for k in ["pessoa física", "pessoa fisica", "pessoas físicas", "cpf", "artista individual", "agente cultural"]):
        perfis.append("PF")
    if any(k in t for k in [" mei", "mei ", "mei,", "mei.", "microempreendedor"]):
        perfis.append("MEI")
    if any(k in t for k in ["pessoa jurídica", "pessoa juridica", "pessoas jurídicas", "cnpj", " osc", "organização da sociedade civil", "empresa", "associação", "cooperativa"]):
        perfis.append("PJ")

    return " / ".join(perfis) if perfis else "PF / MEI / PJ"


def classificar_area(texto: str) -> str:
    t = texto.lower()
    areas = []
    if any(k in t for k in ["música", "musica", "sonor", "dj", "fonográf", "festival", "show", "banda", "concerto"]):
        areas.append("Música")
    if any(k in t for k in ["urbana", "hip hop", "eletrônic", "cultura digital", "economia criativa", "audiovisual"]):
        areas.append("Cultura Urbana / Digital")
    if any(k in t for k in ["of
