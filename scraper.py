import os
import re
import hashlib
from datetime import datetime
import requests
from bs4 import BeautifulSoup

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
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
            dt = datetime(int(ano), int(mes), int(dia))
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            return None
    return None


def classificar_escopo_e_local(texto: str):
    t = texto.lower()
    cidades_sc = ["gaspar", "blumenau", "itajaí", "itajai", "florianópolis", "joinville", "timbó", "navegantes", "brusque", "balneário camboriú"]
    for c in cidades_sc:
        if c in t:
            return "Municipal", f"{c.title()} - SC"
    if any(k in t for k in ["santa catarina", "fcc", "elisabete anderle", "pic ", "catarinense", "sc"]):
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


def coletar_edital_cultural():
    resultados = []
    urls = [
        "https://editalcultural.com.br/editais-sc/",
        "https://editalcultural.com.br/"
    ]
    for url in urls:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=20)
            if resp.status_code != 200:
                continue
            soup = BeautifulSoup(resp.text, "html.parser")
            artigos = soup.select("article, .post, .entry")[:15]
            for art in artigos:
                link_tag = art.select_one("h2 a, h3 a, .entry-title a")
                if not link_tag:
                    continue
                titulo = link_tag.get_text(strip=True)
                href = link_tag.get("href", "")
                resumo = art.get_text(" ", strip=True)
                escopo, local = classificar_escopo_e_local(f"{titulo} {resumo}")
                exige_res = "Sim" if escopo in ["Municipal", "Estadual"] else "Não"

                resultados.append({
                    "chave_unica": gerar_chave(href or titulo),
                    "status": "Novo",
                    "nome": titulo[:220],
                    "orgao": "Edital Cultural (Agregador)",
                    "area_cultural": classificar_area(f"{titulo} {resumo}"),
                    "escopo": escopo,
                    "localidade": local,
                    "exige_residencia": exige_res,
                    "proponente": classificar_proponente(resumo),
                    "mecanismo": classificar_mecanismo(f"{titulo} {resumo}"),
                    "valor_projeto": extrair_valor(resumo),
                    "prazo_inscricao": extrair_data(resumo),
                    "tempo_execucao": "Conforme edital",
                    "link_oficial": href
                })
        except Exception as e:
            print(f"Erro em {url}: {e}")
    return resultados


def coletar_mapa_cultura():
    resultados = []
    api_url = "https://mapas.cultura.gov.br/api/opportunity/find"
    params = {
        "@select": "id,name,shortDescription,registrationFrom,registrationTo,singleUrl",
        "@limit": 25,
        "@order": "createTimestamp DESC"
    }
    try:
        resp = requests.get(api_url, params=params, headers=HEADERS, timeout=25)
        if resp.status_code == 200:
            dados = resp.json()
            for item in dados:
                nome = item.get("name", "").strip()
                desc = item.get("shortDescription", "") or ""
                link = item.get("singleUrl") or f"https://mapas.cultura.gov.br/oportunidade/{item.get('id')}"
                reg_to = item.get("registrationTo")
                prazo = None
                if isinstance(reg_to, dict) and reg_to.get("date"):
                    prazo = reg_to["date"][:10]
                elif isinstance(reg_to, str) and len(reg_to) >= 10:
                    prazo = reg_to[:10]

                escopo, local = classificar_escopo_e_local(f"{nome} {desc}")
                resultados.append({
                    "chave_unica": gerar_chave(link),
                    "status": "Novo",
                    "nome": nome[:220],
                    "orgao": "Mapa da Cultura / MinC",
                    "area_cultural": classificar_area(f"{nome} {desc}"),
                    "escopo": escopo,
                    "localidade": local,
                    "exige_residencia": "Sim" if escopo != "Nacional" else "Não",
                    "proponente": classificar_proponente(desc),
                    "mecanismo": classificar_mecanismo(f"{nome} {desc}"),
                    "valor_projeto": extrair_valor(desc),
                    "prazo_inscricao": prazo,
                    "tempo_execucao": "Conforme edital",
                    "link_oficial": link
                })
    except Exception as e:
        print(f"Erro Mapa da Cultura: {e}")
    return resultados


def coletar_fcc_sc():
    resultados = []
    url = "https://www.cultura.sc.gov.br/editais"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "html.parser")
            for a in soup.select("a[href*='edital'], a[href*='premio'], a[href*='pnab']")[:15]:
                titulo = a.get_text(strip=True)
                if len(titulo) < 12:
                    continue
                href = a.get("href", "")
                if href.startswith("/"):
                    href = f"https://www.cultura.sc.gov.br{href}"
                resultados.append({
                    "chave_unica": gerar_chave(href or titulo),
                    "status": "Novo",
                    "nome": titulo[:220],
                    "orgao": "Fundação Catarinense de Cultura (FCC)",
                    "area_cultural": classificar_area(titulo),
                    "escopo": "Estadual",
                    "localidade": "Santa Catarina - SC",
                    "exige_residencia": "Sim",
                    "proponente": "PF / MEI / PJ",
                    "mecanismo": classificar_mecanismo(titulo),
                    "valor_projeto": 0.0,
                    "prazo_inscricao": extrair_data(titulo),
                    "tempo_execucao": "Conforme edital",
                    "link_oficial": href
                })
    except Exception as e:
        print(f"Erro FCC SC: {e}")
    return resultados


def salvar_no_supabase(lista_editais):
    if not SUPABASE_URL or not SUPABASE_KEY:
        print("ERRO: SUPABASE_URL ou SUPABASE_KEY não configurados.")
        return

    unicos = {}
    for ed in lista_editais:
        if ed.get("nome"):
            unicos[ed["chave_unica"]] = ed

    payload = list(unicos.values())
    if not payload:
        print("Nenhum edital encontrado nesta rodada.")
        return

    endpoint = f"{SUPABASE_URL}/rest/v1/editais?on_conflict=chave_unica"
    headers = {
        "apikey": SUPABASE_KEY,
        "Content-Type": "application/json",
        "Prefer": "resolution=ignore-duplicates"
    }
    if not SUPABASE_KEY.startswith("sb_"):
        headers["Authorization"] = f"Bearer {SUPABASE_KEY}"

    resp = requests.post(endpoint, json=payload, headers=headers, timeout=30)
    print(f"Status Supabase: {resp.status_code} | Total enviado: {len(payload)}")
    if resp.status_code >= 400:
        print("Detalhe:", resp.text)


if __name__ == "__main__":
    print("Iniciando varredura Editais Hunter...")
    ec = coletar_edital_cultural()
    mc = coletar_mapa_cultura()
    fcc = coletar_fcc_sc()
    print(f"Coletados -> Edital Cultural: {len(ec)} | Mapa da Cultura: {len(mc)} | FCC SC: {len(fcc)}")
    salvar_no_supabase(ec + mc + fcc)
