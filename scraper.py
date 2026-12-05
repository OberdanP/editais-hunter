import os
import re
import hashlib
import xml.etree.ElementTree as ET
from datetime import datetime
import requests
from bs4 import BeautifulSoup

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()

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
    "festival", "bolsa", "circulação", "circulacao", "credenciamento"
]


def gerar_chave(texto: str) -> str:
    return hashlib.md5(texto.strip().lower().encode("utf-8")).hexdigest()[:16]


def eh_edital_real(titulo: str, texto: str) -> bool:
    base = f"{titulo} {texto[:400]}".lower()
    if any(b in titulo.lower() for b in ["como escrever", "dicas para", "o que é", "entenda como", "guia completo"]):
        return False
    return any(t in base for t in TERMOS_EDITAL)


def limpar_nome_edital(titulo: str) -> str:
    t = re.sub(r"\s+", " ", titulo).strip()
    prefixos = [
        r"^(estão\s+)?abertas\s+(as\s+)?inscrições\s+(para\s+(o|a|os|as)?\s*)?",
        r"^inscrições\s+abertas\s+(para\s+(o|a|os|as)?\s*)?",
        r"^(saiu|confira|veja|conheça|lançado|publicado)\s+(o|a|os|as)?\s*",
        r"^(governo|prefeitura|ministério|minc|fcc|funarte)\s+(lança|abre|publica|divulga)\s+(o|a|os|as)?\s*"
    ]
    for p in prefixos:
        novo = re.sub(p, "", t, flags=re.IGNORECASE).strip(" :-–—")
        if len(novo) >= 15:
            t = novo
    return (t[0].upper() + t[1:])[:220] if t else titulo[:220]


def extrair_valor_projeto(texto: str) -> float:
    t = texto.replace("\xa0", " ")

    def converter_num(num_str: str, mult: str = "") -> float:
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

    # 1. Prioriza valores explicitamente por projeto / prêmio / cachê
    padrao_proj = r"(?:por\s+projeto|por\s+proposta|valor\s+individual|pr[êe]mios?\s+de|cach[êe]s?\s+de|bolsas?\s+de|apoio\s+de|at[ée])\s*R\$\s*([\d\.]+(?:,\d{2})?)\s*(milh(?:ão|ões|ao|oes)|mil)?"
    vals_proj = []
    for m in re.finditer(padrao_proj, t, flags=re.IGNORECASE):
        v = converter_num(m.group(1), m.group(2) or "")
        if 500 <= v <= 600_000:
            vals_proj.append(v)
    if vals_proj:
        return max(vals_proj)

    # 2. Busca valores gerais em R$, ignorando montantes globais milionários quando houver valores de projeto
    vals_gerais = []
    for m in re.finditer(r"R\$\s*([\d\.]+(?:,\d{2})?)\s*(milh(?:ão|ões|ao|oes)|mil)?", t, flags=re.IGNORECASE):
        v = converter_num(m.group(1), m.group(2) or "")
        if 500 <= v <= 500_000:
            vals_gerais.append(v)
    if vals_gerais:
        return max(vals_gerais)

    return 0.0


def extrair_prazo_inscricao(texto: str):
    t = texto.lower()
    # Foca primeiro nos trechos próximos a palavras de prazo
    trechos = []
    for m in re.finditer(r"(?:inscri[çc][õo]es|prazo|at[ée]|encerram|submiss[ãa]o|envio).{0,90}", t):
        trechos.append(m.group(0))
    trechos.append(t)

    for bloco in trechos:
        # Formato DD/MM/YYYY ou DD.MM.YYYY
        m_num = re.search(r"(\d{1,2})[/\.](\d{1,2})[/\.](202\d)", bloco)
        if m_num:
            dia, mes, ano = map(int, m_num.groups())
            try:
                return datetime(ano, mes, dia).strftime("%Y-%m-%d")
            except ValueError:
                pass

        # Formato por extenso: "15 de janeiro de 2027"
        m_ext = re.search(r"(\d{1,2})\s+de\s+([a-zç]+)\s+de\s+(202\d)", bloco)
        if m_ext:
            dia = int(m_ext.group(1))
            mes = MESES_PT.get(m_ext.group(2))
            ano = int(m_ext.group(3))
            if mes:
                try:
                    return datetime(ano, mes, dia).strftime("%Y-%m-%d")
                except ValueError:
                    pass
    return None


def extrair_tempo_execucao(texto: str) -> str:
    t = texto.lower()
    m = re.search(
        r"(?:execu[çc][ãa]o|realiza[çc][ãa]o|vig[êe]ncia|dura[çc][ãa]o|executar).{0,55}?(\d{1,3}\s*(?:meses|m[êe]s|dias|anos?))",
        t
    )
    if m:
        return m.group(1).strip()

    m_data = re.search(r"(?:execu[çc][ãa]o|realiza[çc][ãa]o).{0,45}?at[ée]\s+(\d{2}/\d{2}/202\d)", t)
    if m_data:
        return f"Até {m_data.group(1)}"

    return "Conforme edital"


def extrair_proponente(texto: str) -> str:
    t = texto.lower()

    # Verifica exclusividades primeiro
    if any(k in t for k in ["exclusivo para pessoa jurídica", "exclusivo para pessoa juridica", "apenas pessoa jurídica", "apenas pj", "somente pessoa jurídica", "vedada a participação de pessoa física"]):
        return "MEI / PJ" if "mei" in t else "PJ"
    if any(k in t for k in ["exclusivo para pessoa física", "exclusivo para pessoa fisica", "apenas pessoa física", "somente pessoa física", "somente pf"]):
        return "PF"

    perfis = []
    if any(k in t for k in ["pessoa física", "pessoa fisica", "pessoas físicas", "cpf", "artista individual", "agente cultural individual"]):
        perfis.append("PF")
    if any(k in t for k in [" mei", "mei ", "mei,", "mei.", "microempreendedor"]):
        perfis.append("MEI")
    if any(k in t for k in ["pessoa jurídica", "pessoa juridica", "pessoas jurídicas", "cnpj", " osc", "organização da sociedade civil", "empresa", "associação", "cooperativa", "entidade cultural"]):
        perfis.append("PJ")

    return " / ".join(perfis) if perfis else "PF / MEI / PJ"


def classificar_escopo_e_local(texto: str):
    t = texto.lower()
    cidades_sc = ["gaspar", "blumenau", "itajaí", "itajai", "florianópolis", "joinville", "timbó", "navegantes", "brusque", "balneário camboriú", "chapecó", "criciúma", "lages"]
    for c in cidades_sc:
        if c in t:
            return "Municipal", f"{c.title()} - SC"
    if any(k in t for k in ["santa catarina", "fcc", "elisabete anderle", "pic ", "catarinense", " sc ", "/sc"]):
        return "Estadual", "Santa Catarina - SC"
    return "Nacional", "Brasil"


def classificar_area(texto: str) -> str:
    t = texto.lower()
    areas = []
    if any(k in t for k in ["música", "musica", "sonor", "dj", "fonográf", "festival", "show", "banda", "concerto"]):
        areas.append("Música")
    if any(k in t for k in ["urbana", "hip hop", "eletrônic", "cultura digital", "economia criativa", "audiovisual"]):
        areas.append("Cultura Urbana / Digital")
    if any(k in t for k in ["oficina", "formação", "capacitação", "workshop"]):
        areas.append("Formação")
    return " / ".join(areas) if areas else "Cultura Geral"


def classificar_mecanismo(texto: str) -> str:
    t = texto.lower()
    if any(k in t for k in ["prêmio", "premio", "trajetória", "trajetoria"]):
        return "Prêmio"
    if any(k in t for k in ["credenciamento", "cachê", "cache", "contratação"]):
        return "Cachê / Credenciamento"
    if any(k in t for k in ["incentivo fiscal", "rouanet", "pic "]):
        return "Incentivo Fiscal"
    return "Fomento Direto"


def montar_registro(titulo_bruto: str, texto_completo: str, link_oficial: str, orgao: str, escopo_forca=None, local_forca=None):
    nome = limpar_nome_edital(titulo_bruto)
    base = f"{nome} {texto_completo}"
    escopo, local = (escopo_forca, local_forca) if escopo_forca else classificar_escopo_e_local(base)
    return {
        "chave_unica": gerar_chave(nome),
        "status": "Novo",
        "nome": nome,
        "orgao": orgao[:120],
        "area_cultural": classificar_area(base),
        "escopo": escopo,
        "localidade": local,
        "exige_residencia": "Sim" if escopo in ["Municipal", "Estadual"] else "Não",
        "proponente": extrair_proponente(base),
        "mecanismo": classificar_mecanismo(base),
        "valor_projeto": extrair_valor_projeto(base),
        "prazo_inscricao": extrair_prazo_inscricao(base),
        "tempo_execucao": extrair_tempo_execucao(base),
        "link_oficial": link_oficial
    }


def coletar_edital_cultural():
    resultados = []
    feeds = [
        ("https://editalcultural.com.br/editais-sc/feed/", "Edital Cultural (SC)"),
        ("https://editalcultural.com.br/category/musica/feed/", "Edital Cultural (Música)"),
        ("https://editalcultural.com.br/feed/", "Edital Cultural")
    ]
    ns = {"content": "http://purl.org/rss/1.0/modules/content/"}

    for url, orgao in feeds:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=20)
            if resp.status_code != 200:
                continue
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:15]:
                titulo = (item.findtext("title") or "").strip()
                link_post = (item.findtext("link") or "").strip()
                content_el = item.find("content:encoded", ns)
                html_corpo = content_el.text if (content_el is not None and content_el.text) else (item.findtext("description") or "")

                soup = BeautifulSoup(html_corpo, "html.parser")
                texto_limpo = soup.get_text(" ", strip=True)

                if not eh_edital_real(titulo, texto_limpo):
                    continue

                # Tenta extrair o link direto do órgão oficial dentro da publicação
                link_direto = link_post
                for a in soup.select("a[href]"):
                    href = a.get("href", "")
                    if any(dom in href for dom in [".gov.br", "prosas.com.br", "mapas.cultura", "mapascultura", ".pdf"]):
                        link_direto = href
                        break

                resultados.append(montar_registro(titulo, texto_limpo, link_direto, orgao))
        except Exception as e:
            print(f"Erro feed {url}: {e}")
    return resultados


def coletar_paginas_oficiais():
    resultados = []
    fontes = [
        ("https://www.cultura.sc.gov.br/editais", "Fundação Catarinense de Cultura (FCC)", "Estadual", "Santa Catarina - SC"),
        ("https://www.gov.br/cultura/pt-br/assuntos/editais", "Ministério da Cultura (MinC)", "Nacional", "Brasil"),
        ("https://www.gov.br/funarte/pt-br/editais-1", "Funarte / MinC", "Nacional", "Brasil")
    ]
    for url_lista, orgao, escopo, local in fontes:
        try:
            resp = requests.get(url_lista, headers=HEADERS, timeout=18)
            if resp.status_code != 200:
                continue
            soup = BeautifulSoup(resp.text, "html.parser")
            vistos = set()
            for a in soup.select("a[href]"):
                titulo = re.sub(r"\s+", " ", a.get_text(strip=True))
                href = a.get("href", "")
                if len(titulo) < 18 or href in vistos:
                    continue
                if not any(k in f"{titulo} {href}".lower() for k in ["edital", "chamamento", "premio", "prêmio", "pnab", "selecao", "seleção"]):
                    continue
                if href.startswith("/"):
                    base_dom = "/".join(url_lista.split("/")[:3])
                    href = f"{base_dom}{href}"
                if not href.startswith("http"):
                    continue
                vistos.add(href)

                # Lê a página interna do edital para extrair valor, prazo, execução e PF/PJ
                texto_interno = titulo
                try:
                    r_int = requests.get(href, headers=HEADERS, timeout=10)
                    if r_int.status_code == 200:
                        s_int = BeautifulSoup(r_int.text, "html.parser")
                        corpo = s_int.select_one("#content-core, main, article, .conteudo") or s_int
                        texto_interno = corpo.get_text(" ", strip=True)[:6000]
                except Exception:
                    pass

                resultados.append(montar_registro(titulo, texto_interno, href, orgao, escopo, local))
                if len(vistos) >= 10:
                    break
        except Exception as e:
            print(f"Erro portal {orgao}: {e}")
    return resultados


def coletar_mapas_culturais():
    resultados = []
    apis = [
        ("https://mapascultura.sc.gov.br/api/opportunity/find", "Mapa Cultural SC", "Estadual", "Santa Catarina - SC"),
        ("https://mapas.cultura.gov.br/api/opportunity/find", "Mapa da Cultura / MinC", None, None)
    ]
    headers_api = {
        **HEADERS,
        "Accept": "application/json",
        "X-Requested-With": "XMLHttpRequest"
    }
    params = {
        "@select": "id,name,shortDescription,longDescription,registrationTo,singleUrl",
        "@limit": 20,
        "@order": "createTimestamp DESC"
    }
    for api_url, orgao, escopo_f, local_f in apis:
        try:
            resp = requests.get(api_url, params=params, headers=headers_api, timeout=18)
            if resp.status_code != 200 or not resp.text.strip().startswith("["):
                continue
            for item in resp.json():
                nome = (item.get("name") or "").strip()
                desc = f"{item.get('shortDescription') or ''} {item.get('longDescription') or ''}"
                if not nome or not eh_edital_real(nome, desc):
                    continue
                link = item.get("singleUrl") or api_url.replace("/api/opportunity/find", f"/oportunidade/{item.get('id')}")
                reg = montar_registro(nome, desc, link, orgao, escopo_f, local_f)

                reg_to = item.get("registrationTo")
                if isinstance(reg_to, dict) and reg_to.get("date"):
                    reg["prazo_inscricao"] = reg_to["date"][:10]
                elif isinstance(reg_to, str) and len(reg_to) >= 10:
                    reg["prazo_inscricao"] = reg_to[:10]

                resultados.append(reg)
        except Exception as e:
            print(f"Erro API {orgao}: {e}")
    return resultados


def salvar_no_supabase(lista_editais):
    if not SUPABASE_URL or not SUPABASE_KEY:
        print("ERRO: SUPABASE_URL ou SUPABASE_KEY não configurados.")
        return

    headers = {
        "apikey": SUPABASE_KEY,
        "Content-Type": "application/json",
        "Prefer": "return=minimal"
    }
    if SUPABASE_KEY.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {SUPABASE_KEY}"

    # Remove matérias antigas do Google News da base para manter apenas editais catalogados
    requests.delete(f"{SUPABASE_URL}/rest/v1/editais?link_oficial=ilike.*news.google.com*", headers=headers, timeout=20)

    unicos = {}
    for ed in lista_editais:
        if ed.get("nome"):
            unicos[ed["chave_unica"]] = ed

    payload = list(unicos.values())
    print(f"Editais reais catalogados nesta rodada: {len(payload)}")
    if not payload:
        return

    existentes = set()
    resp_get = requests.get(f"{SUPABASE_URL}/rest/v1/editais?select=chave_unica", headers=headers, timeout=20)
    if resp_get.status_code == 200:
        existentes = {row["chave_unica"] for row in resp_get.json() if row.get("chave_unica")}

    novos = [item for item in payload if item["chave_unica"] not in existentes]
    if not novos:
        print("Nenhum edital inédito novo para inserir.")
        return

    resp_post = requests.post(f"{SUPABASE_URL}/rest/v1/editais", json=novos, headers=headers, timeout=30)
    print(f"Status Supabase: {resp_post.status_code} | Novos editais salvos: {len(novos)}")
    if resp_post.status_code >= 400:
        print("Detalhe:", resp_post.text)


if __name__ == "__main__":
    print("Iniciando varredura de editais catalogados...")
    todos = []
    todos.extend(coletar_edital_cultural())
    todos.extend(coletar_paginas_oficiais())
    todos.extend(coletar_mapas_culturais())
    salvar_no_supabase(todos)
