import os
import re
import hashlib
import xml.etree.ElementTree as ET
from urllib.parse import quote
from datetime import datetime
import requests
from bs4 import BeautifulSoup

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/xml, application/json, text/xml;q=0.9, */*;q=0.8"
}


def gerar_chave(texto: str) -> str:
    return hashlib.md5(texto.strip().lower().encode("utf-8")).hexdigest()[:16]


def extrair_valor(texto: str) -> float:
    matches = re.findall(r"R\$\s*([\d\.]+,\d{2}|\d[\d\.]*)", texto)
    valores = []
    for m in matches:
        limpo = m.replace(".", "").replace(",", ".")
        try:
            v = float(limpo)
            if 500 <= v <= 500000:
                valores.append(v)
        except ValueError:
            pass
    return max(valores) if valores else 0.0


def extrair_data(texto: str):
    match = re.search(r"(\d{2})/(\d{2})/(202\d)", texto)
    if match:
        dia, mes, ano = match.groups()
        try:
            return datetime(int(ano), int(mes), int(dia)).strftime("%Y-%m-%d")
        except ValueError:
            return None
    return None


def classificar_escopo_e_local(texto: str):
    t = texto.lower()
    cidades_sc = ["gaspar", "blumenau", "itajaí", "itajai", "florianópolis", "joinville", "timbó", "navegantes", "brusque", "balneário camboriú"]
    for c in cidades_sc:
        if c in t:
            return "Municipal", f"{c.title()} - SC"
    if any(k in t for k in ["santa catarina", "fcc", "elisabete anderle", "pic ", "catarinense", " sc"]):
        return "Estadual", "Santa Catarina - SC"
    return "Nacional", "Brasil"


def classificar_area(texto: str) -> str:
    t = texto.lower()
    areas = []
    if any(k in t for k in ["música", "musica", "sonor", "dj", "fonográf", "festival", "show", "banda"]):
        areas.append("Música")
    if any(k in t for k in ["urbana", "hip hop", "eletrônic", "cultura digital", "economia criativa"]):
        areas.append("Cultura Urbana / Digital")
    if any(k in t for k in ["oficina", "formação", "capacitação", "workshop"]):
        areas.append("Formação")
    return " / ".join(areas) if areas else "Cultura Geral"


def classificar_mecanismo(texto: str) -> str:
    t = texto.lower()
    if "prêmio" in t or "premio" in t or "trajetória" in t:
        return "Prêmio"
    if "credenciamento" in t or "cachê" in t or "contratação" in t:
        return "Cachê / Credenciamento"
    if "incentivo" in t or "rouanet" in t or "pic" in t:
        return "Incentivo Fiscal"
    return "Fomento Direto"


def classificar_proponente(texto: str) -> str:
    t = texto.lower()
    perfis = []
    if "pessoa física" in t or "cpf" in t:
        perfis.append("PF")
    if "mei" in t or "microempreendedor" in t:
        perfis.append("MEI")
    if "pessoa jurídica" in t or "cnpj" in t or "osc" in t:
        perfis.append("PJ")
    return " / ".join(perfis) if perfis else "PF / MEI / PJ"


def coletar_rss(url: str, orgao_padrao: str, limite: int = 15):
    resultados = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            print(f"Aviso RSS ({resp.status_code}) em {orgao_padrao}")
            return resultados

        root = ET.fromstring(resp.content)
        for item in root.findall(".//item")[:limite]:
            titulo = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            desc_html = item.findtext("description") or ""
            desc = BeautifulSoup(desc_html, "html.parser").get_text(" ", strip=True)

            source_tag = item.find("source")
            orgao = source_tag.text.strip() if (source_tag is not None and source_tag.text) else orgao_padrao
            if " - " in titulo and source_tag is not None:
                titulo = titulo.rsplit(" - ", 1)[0].strip()

            if not titulo:
                continue

            texto_completo = f"{titulo} {desc}"
            escopo, local = classificar_escopo_e_local(texto_completo)
            resultados.append({
                "chave_unica": gerar_chave(titulo),
                "status": "Novo",
                "nome": titulo[:220],
                "orgao": orgao[:120],
                "area_cultural": classificar_area(texto_completo),
                "escopo": escopo,
                "localidade": local,
                "exige_residencia": "Sim" if escopo in ["Municipal", "Estadual"] else "Não",
                "proponente": classificar_proponente(texto_completo),
                "mecanismo": classificar_mecanismo(texto_completo),
                "valor_projeto": extrair_valor(texto_completo),
                "prazo_inscricao": extrair_data(texto_completo),
                "tempo_execucao": "Conforme edital",
                "link_oficial": link
            })
    except Exception as e:
        print(f"Erro RSS ({orgao_padrao}): {e}")
    return resultados


def coletar_todas_fontes():
    todos = []
    # 1. Feed direto Edital Cultural
    todos.extend(coletar_rss("https://editalcultural.com.br/feed/", "Edital Cultural", 15))

    # 2. Radar Google News RSS (SC, Vale do Itajaí e Editais Federais)
    buscas = [
        ('edital cultura "santa catarina" OR "FCC"', "Radar SC / FCC"),
        ('edital cultura (gaspar OR blumenau OR itajai OR joinville OR florianopolis)', "Radar Municipal SC"),
        ('edital cultura ("PNAB" OR "Aldir Blanc" OR "Funarte" OR "MinC")', "Radar Federal / MinC")
    ]
    for query, fonte in buscas:
        rss_url = f"https://news.google.com/rss/search?q={quote(query)}&hl=pt-BR&gl=BR&ceid=BR:pt-419"
        todos.extend(coletar_rss(rss_url, fonte, 12))

    return todos


def salvar_no_supabase(lista_editais):
    if not SUPABASE_URL or not SUPABASE_KEY:
        print("ERRO: SUPABASE_URL ou SUPABASE_KEY não configurados.")
        return

    unicos = {}
    for ed in lista_editais:
        if ed.get("nome"):
            unicos[ed["chave_unica"]] = ed

    payload = list(unicos.values())
    print(f"Total único coletado: {len(payload)}")
    if not payload:
        return

    headers = {
        "apikey": SUPABASE_KEY,
        "Content-Type": "application/json",
        "Prefer": "return=minimal"
    }
    if SUPABASE_KEY.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {SUPABASE_KEY}"

    # Verifica chaves já existentes para evitar duplicatas sem depender de constraint
    existentes = set()
    resp_get = requests.get(f"{SUPABASE_URL}/rest/v1/editais?select=chave_unica", headers=headers, timeout=20)
    if resp_get.status_code == 200:
        existentes = {row["chave_unica"] for row in resp_get.json() if row.get("chave_unica")}
    else:
        print(f"Aviso leitura Supabase ({resp_get.status_code}): {resp_get.text}")

    novos = [item for item in payload if item["chave_unica"] not in existentes]
    if not novos:
        print("Banco já está atualizado (nenhum edital inédito nesta rodada).")
        return

    resp_post = requests.post(f"{SUPABASE_URL}/rest/v1/editais", json=novos, headers=headers, timeout=30)
    print(f"Status Supabase: {resp_post.status_code} | Novos salvos: {len(novos)}")
    if resp_post.status_code >= 400:
        print("Detalhe erro:", resp_post.text)


if __name__ == "__main__":
    print("Iniciando varredura Editais Hunter...")
    lista = coletar_todas_fontes()
    salvar_no_supabase(lista)
