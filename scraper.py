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
ANO_MIN = 2026

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0.0.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9"
}

MESES = {
    "janeiro": 1, "fevereiro": 2, "março": 3, "marco": 3,
    "abril": 4, "maio": 5, "junho": 6, "julho": 7,
    "agosto": 8, "setembro": 9, "outubro": 10,
    "novembro": 11, "dezembro": 12
}

TERMOS_EDITAL = [
    "edital", "chamamento", "prêmio", "premio", "seleção pública",
    "fomento", "pnab", "aldir blanc", "rouanet", "ocupação",
    "festival", "bolsa", "circulação", "credenciamento",
    "elisabete anderle", "fluxo contínuo", "fluxo continuo"
]

CIDADES_SC = [
    "gaspar", "blumenau", "itajaí", "itajai", "brusque", "balneário camboriú",
    "timbó", "timbo", "indaial", "pomerode", "navegantes", "ilhota",
    "camboriú", "florianópolis", "florianopolis", "joinville", "chapecó",
    "criciúma", "lages", "jaraguá do sul", "palhoça", "são josé",
    "tubarão", "rio do sul", "itapema", "penha", "piçarras", "tijucas"
]

CIDADES_PR_RS = [
    "curitiba", "londrina", "maringá", "maringa", "ponta grossa", "cascavel",
    "porto alegre", "caxias do sul", "pelotas", "canoas", "santa maria",
    "novo hamburgo", "são leopoldo", "passo fundo"
]


def gerar_chave(texto):
    limpo = re.sub(r"[^a-z0-9]", "", texto.lower())
    return hashlib.md5(limpo.encode("utf-8")).hexdigest()[:16]


def eh_vigente(titulo, texto, prazo_iso, pub_ano=None):
    tit = titulo.lower()
    base = f"{titulo} {texto[:2500]}".lower()

    bloqueados = [
        "como escrever", "dicas para", "o que é", "entenda como",
        "resultado final", "homologação", "homologacao", "ata de reunião",
        "lista de habilitados", "lista de inscritos", "prestação de contas",
        "inabilitados", "suplentes"
    ]
    if any(b in tit for b in bloqueados):
        return False

    if not any(t in base for t in TERMOS_EDITAL):
        return False

    if prazo_iso:
        try:
            return datetime.strptime(prazo_iso, "%Y-%m-%d").date() >= HOJE
        except ValueError:
            pass

    anos_velhos = [str(a) for a in range(2018, ANO_MIN)]
    if any(a in tit for a in anos_velhos) and not any(v in tit for v in ["2026", "2027"]):
        return False

    if any(v in base for v in ["2026", "2027", "fluxo contínuo", "fluxo continuo", "inscrições abertas"]):
        return True
    if pub_ano and pub_ano >= ANO_MIN:
        return True

    return False


def avaliar_elegibilidade(texto, escopo_f=None, local_f=None):
    t = texto.lower()
    sem_res = any(k in t for k in [
        "sem exigência de residência", "sem comprovante de residência",
        "sem comprovação de residência", "todo o brasil", "todo território nacional"
    ])

    if local_f and "- sc" in local_f.lower():
        return escopo_f or "Municipal", local_f, ("Não" if sem_res else "Sim (SC)"), True

    for c in CIDADES_SC:
        if re.search(rf"\b{re.escape(c)}\b", t):
            return "Municipal", f"{c.title()} - SC", ("Não" if sem_res else "Sim (SC)"), True

    if any(k in t for k in ["santa catarina", "fcc", "elisabete anderle", "catarinense", "mapascultura.sc", " sc ", "/sc", "-sc"]):
        return "Estadual", "Santa Catarina - SC", ("Não" if sem_res else "Sim (SC)"), True

    exige_fora = any(k in t for k in [
        "comprovação de residência", "comprovacao de residencia", "comprovante de residência",
        "residentes no paraná", "residentes no parana", "residentes no rio grande do sul",
        "residentes no estado", "residentes no município", "residentes no municipio",
        "sediados no paraná", "sediados no rio grande do sul", "domiciliados no estado",
        "domiciliados no município", "exclusivo para residentes"
    ])
    if exige_fora:
        return None, None, None, False

    aberto = sem_res or any(k in t for k in [
        "todo territorio nacional", "âmbito nacional", "ambito nacional",
        "proponentes de qualquer estado", "região sul", "regiao sul", "abrangência nacional"
    ])

    eh_pr_rs = any(re.search(rf"\b{re.escape(c)}\b", t) for c in CIDADES_PR_RS) or any(
        k in t for k in ["paraná", "parana", "profice", "seec-pr", "rio grande do sul", "sedac", "procultura", "fac rs", " pr ", " rs "]
    )
    if eh_pr_rs:
        if aberto:
            return "Regional (Sul)", "Sul - PR/RS (Aberto)", "Não (Aberto)", True
        return None, None, None, False

    return "Nacional", "Brasil", "Não", True


def limpar_nome(titulo):
    t = re.sub(r"\s+", " ", titulo).strip()
    prefixos = [
        r"^(estão\s+)?abertas\s+(as\s+)?inscrições\s+(para\s+(o|a|os|as)?\s*)?",
        r"^inscrições\s+abertas\s+(para\s+(o|a|os|as)?\s*)?",
        r"^(saiu|confira|veja|conheça|lançado|publicado)\s+(o|a|os|as)?\s*"
    ]
    for p in prefixos:
        novo = re.sub(p, "", t, flags=re.IGNORECASE).strip(" :-–—|")
        if len(novo) >= 15:
            t = novo
    return (t[0].upper() + t[1:])[:220] if t else titulo[:220]


def extrair_valor(texto):
    t = texto.replace("\xa0", " ")

    def conv(num_str, mult=""):
        try:
            v = float(num_str.replace(".", "").replace(",", "."))
            if "milh" in mult.lower():
                v *= 1_000_000
            elif "mil" in mult.lower():
                v *= 1_000
            return v
        except ValueError:
            return 0.0

    padrao = r"(?:R\$\s*([\d\.]+(?:,\d{2})?)\s*(milh(?:ão|ões|ao|oes)|mil)?|(\d{1,3}(?:\.\d{3})*)\s+mil\s+reais)"
    vals = []
    for m in re.finditer(padrao, t, flags=re.IGNORECASE):
        v = conv(m.group(1), m.group(2) or "") if m.group(1) else conv(m.group(3), "mil")
        if 500 <= v <= 500_000:
            vals.append(v)
    return max(vals) if vals else 0.0


def extrair_prazo(texto):
    t = texto.lower()
    trechos = [m.group(0) for m in re.finditer(r"(?:inscri[çc][õo]es|prazo|at[ée]|encerram|submiss[ãa]o|prorrogad).{0,100}", t)]
    trechos.append(t)

    for bloco in trechos:
        datas = []
        for m in re.finditer(r"(\d{1,2})[/\.](\d{1,2})[/\.](202\d)", bloco):
            d, mes, a = map(int, m.groups())
            try:
                datas.append(datetime(a, mes, d).date())
            except ValueError:
                pass
        for m in re.finditer(r"(\d{1,2})\s+de\s+([a-zç]+)\s+de\s+(202\d)", bloco):
            d, mes, a = int(m.group(1)), MESES.get(m.group(2)), int(m.group(3))
            if mes:
                try:
                    datas.append(datetime(a, mes, d).date())
                except ValueError:
                    pass
        if datas:
            return max(datas).strftime("%Y-%m-%d")
    return None


def extrair_execucao(texto):
    t = texto.lower()
    if "fluxo contínuo" in t or "fluxo continuo" in t:
        return "Fluxo contínuo"
    m = re.search(r"(?:execu[çc][ãa]o|realiza[çc][ãa]o|vig[êe]ncia|dura[çc][ãa]o).{0,50}?(\d{1,3}\s*(?:meses|m[êe]s|dias|anos?))", t)
    return m.group(1).strip() if m else "Conforme edital"


def extrair_proponente(texto):
    t = texto.lower()
    if any(k in t for k in ["exclusivo para pessoa jurídica", "apenas pessoa jurídica", "somente pj", "vedada a participação de pessoa física"]):
        return "MEI / PJ" if "mei" in t else "PJ"
    if any(k in t for k in ["exclusivo para pessoa física", "apenas pessoa física", "somente pf"]):
        return "PF"

    perfis = []
    if any(k in t for k in ["pessoa física", "pessoa fisica", "cpf", "artista individual"]):
        perfis.append("PF")
    if any(k in t for k in [" mei", "mei ", "mei,", "microempreendedor"]):
        perfis.append("MEI")
    if any(k in t for k in ["pessoa jurídica", "pessoa juridica", "cnpj", " osc", "empresa", "associação"]):
        perfis.append("PJ")
    return " / ".join(perfis) if perfis else "PF / MEI / PJ"


def classificar_area(texto):
    t = texto.lower()
    areas = []
    if any(k in t for k in ["música", "musica", "sonor", "dj", "fonográf", "festival", "show", "banda"]):
        areas.append("Música")
    if any(k in t for k in ["urbana", "hip hop", "eletrônic", "cultura digital", "economia criativa", "audiovisual"]):
        areas.append("Cultura Urbana / Digital")
    if any(k in t for k in ["oficina", "formação", "capacitação", "workshop"]):
        areas.append("Formação")
    return " / ".join(areas) if areas else "Cultura Geral"


def classificar_mecanismo(texto):
    t = texto.lower()
    if any(k in t for k in ["prêmio", "premio", "trajetória"]):
        return "Prêmio"
    if any(k in t for k in ["credenciamento", "cachê", "contratação"]):
        return "Cachê / Credenciamento"
    if any(k in t for k in ["incentivo fiscal", "rouanet", "pic "]):
        return "Incentivo Fiscal"
    return "Fomento Direto"


def montar_registro(titulo_bruto, texto_comp, link, orgao, escopo_f=None, local_f=None, prazo_f=None, pub_ano=None):
    nome = limpar_nome(titulo_bruto)
    base = f"{nome} {texto_comp}"
    prazo = prazo_f or extrair_prazo(base)

    if not eh_vigente(nome, texto_comp, prazo, pub_ano):
        return None

    escopo, local, exige_res, ok = avaliar_elegibilidade(base, escopo_f, local_f)
    if not ok:
        return None

    return {
        "chave_unica": gerar_chave(nome),
        "status": "Novo",
        "nome": nome,
        "orgao": orgao[:120],
        "area_cultural": classificar_area(base),
        "escopo": escopo,
        "localidade": local,
        "exige_residencia": exige_res,
        "proponente": extrair_proponente(base),
        "mecanismo": classificar_mecanismo(base),
        "valor_projeto": extrair_valor(base),
        "prazo_inscricao": prazo,
        "tempo_execucao": extrair_execucao(base),
        "link_oficial": link
    }


def coletar_edital_cultural():
    resultados = []
    feeds = [
        ("https://editalcultural.com.br/editais-sc/feed/", "Edital Cultural (SC)"),
        ("https://editalcultural.com.br/editais-pr/feed/", "Edital Cultural (PR)"),
        ("https://editalcultural.com.br/editais-rs/feed/", "Edital Cultural (RS)"),
        ("https://editalcultural.com.br/editais-nacionais/feed/", "Edital Cultural (Nacional)"),
        ("https://editalcultural.com.br/category/musica/feed/", "Edital Cultural (Música)"),
        ("https://editalcultural.com.br/feed/", "Edital Cultural")
    ]
    ns = {"content": "http://purl.org/rss/1.0/modules/content/"}

    for url, orgao in feeds:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:20]:
                titulo = (item.findtext("title") or "").strip()
                link_post = (item.findtext("link") or "").strip()
                pub_ano = None
                if item.findtext("pubDate"):
                    try:
                        pub_ano = parsedate_to_datetime(item.findtext("pubDate")).year
                    except Exception:
                        pass

                c_el = item.find("content:encoded", ns)
                html_c = c_el.text if (c_el is not None and c_el.text) else (item.findtext("description") or "")
                soup = BeautifulSoup(html_c, "html.parser")
                texto = soup.get_text(" ", strip=True)

                if link_post and (extrair_valor(texto) == 0 or extrair_prazo(texto) is None):
                    try:
                        rp = requests.get(link_post, headers=HEADERS, timeout=8)
                        if rp.status_code == 200:
                            sp = BeautifulSoup(rp.text, "html.parser")
                            art = sp.select_one(".entry-content, article, main") or sp
                            texto = art.get_text(" ", strip=True)[:6000]
                            soup = art
                    except Exception:
                        pass

                link_dir = link_post
                for a in soup.select("a[href]"):
                    href = a.get("href", "")
                    if any(d in href for d in [".gov.br", "prosas.com.br", "mapas.cultura", "mapascultura", ".pdf"]):
                        link_dir = href
                        break

                reg = montar_registro(titulo, texto, link_dir, orgao, pub_ano=pub_ano)
                if reg:
                    resultados.append(reg)
        except Exception as e:
            print(f"Aviso feed {url}: {e}")
    return resultados


def coletar_diarios_sc():
    resultados = []
    desde = (HOJE - timedelta(days=45)).strftime("%Y-%m-%d")
    params = {"querystring": '"edital" "cultura"', "published_since": desde, "size": 30}
    try:
        resp = requests.get("https://queridodiario.ok.org.br/api/gazettes", params=params, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return resultados
        for gaz in resp.json().get("gazettes", []):
            if (gaz.get("state_code") or "").upper() != "SC":
                continue
            cidade = (gaz.get("territory_name") or "").strip()
            exc = BeautifulSoup(" ".join(gaz.get("excerpts") or []), "html.parser").get_text(" ", strip=True)
            m = re.search(r"(edital\s+(?:de\s+chamamento\s+p[úu]blico\s+)?n[º°o\.]?\s*[\d\./-]+[^\.\n]{10,100})", exc, flags=re.IGNORECASE)
            tit = m.group(1).strip() if m else f"Edital Cultural — {cidade}/SC"
            reg = montar_registro(tit, f"{cidade} SC {exc}", gaz.get("url") or "", f"Diário Oficial • {cidade} - SC", "Municipal", f"{cidade} - SC", pub_ano=HOJE.year)
            if reg:
                resultados.append(reg)
    except Exception as e:
        print(f"Aviso Diário SC: {e}")
    return resultados


def coletar_plataformas_indexadas():
    resultados = []
    consultas = [
        ('site:cultura.sc.gov.br (edital OR prêmio OR pnab) 2026', "FCC - SC", "Estadual", "Santa Catarina - SC"),
        ('site:mapascultura.sc.gov.br/oportunidade (edital OR prêmio) 2026', "Mapa Cultural SC", "Estadual", "Santa Catarina - SC"),
        ('(site:gaspar.sc.gov.br OR site:fcblu.com.br OR site:itajai.sc.gov.br OR site:joinville.sc.gov.br) (edital OR cultura) 2026', "Municípios SC", "Municipal", None),
        ('site:prosas.com.br (edital OR prêmio OR cultura OR música) 2026', "Prosas", None, None),
        ('site:mapas.cultura.gov.br/oportunidade (edital OR prêmio) 2026', "Mapa da Cultura / MinC", "Nacional", "Brasil"),
        ('site:gov.br/cultura OR site:gov.br/funarte (edital OR prêmio) 2026', "MinC / Funarte", "Nacional", "Brasil"),
        ('(site:cultura.pr.gov.br OR site:cultura.rs.gov.br) (edital OR prêmio) ("todo o brasil" OR "sem exigência de residência") 2026', "Sul (Aberto p/ SC)", None, None),
        ('site:itaucultural.org.br OR site:naturamusical.com.br (edital OR seleção) 2026', "Editais Privados", "Nacional", "Brasil")
    ]
    for query, orgao, escopo_f, local_f in consultas:
        rss = f"https://news.google.com/rss/search?q={quote(query)}&hl=pt-BR&gl=BR&ceid=BR:pt-419"
        try:
            resp = requests.get(rss, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:12]:
                tit = (item.findtext("title") or "").strip()
                if " - " in tit:
                    tit = tit.rsplit(" - ", 1)[0].strip()
                link = (item.findtext("link") or "").strip()
                desc = BeautifulSoup(item.findtext("description") or "", "html.parser").get_text(" ", strip=True)
                pub_ano = None
                if item.findtext("pubDate"):
                    try:
                        pub_ano = parsedate_to_datetime(item.findtext("pubDate")).year
                    except Exception:
                        pass
                reg = montar_registro(tit, desc, link, orgao, escopo_f, local_f, pub_ano=pub_ano)
                if reg:
                    resultados.append(reg)
        except Exception as e:
            print(f"Aviso busca ({orgao}): {e}")
    return resultados


def enviar_alerta_email(novos):
    if not novos or not (EMAIL_USER and EMAIL_PASS and EMAIL_TO):
        return
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Editais Hunter: {len(novos)} novo(s) edital(is)"
    msg["From"] = EMAIL_USER
    msg["To"] = EMAIL_TO

    blocos = ""
    for ed in novos:
        val = f"R$ {ed['valor_projeto']:,.0f}".replace(",", ".") if ed["valor_projeto"] > 0 else "Ver edital"
        prazo = "/".join(ed["prazo_inscricao"].split("-")[::-1]) if ed["prazo_inscricao"] else "Vigente"
        blocos += f"<p><b>{ed['nome']}</b> ({ed['orgao']} • {ed['localidade']})<br>Valor: {val} | Prazo: {prazo} | Residência: {ed['exige_residencia']}<br><a href='{ed['link_oficial']}'>Abrir Edital</a></p><hr>"

    msg.attach(MIMEText(f"<html><body><h3>Novos editais no Editais Hunter:</h3>{blocos}</body></html>", "html", "utf-8"))
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context()) as s:
            s.login(EMAIL_USER, EMAIL_PASS)
            s.sendmail(EMAIL_USER, EMAIL_TO, msg.as_string())
        print("E-mail enviado!")
    except Exception as e:
        print(f"Erro e-mail: {e}")


def salvar_no_supabase(lista):
    if not SUPABASE_URL or not SUPABASE_KEY:
        print("ERRO: Secrets do Supabase ausentes.")
        return

    headers = {"apikey": SUPABASE_KEY, "Content-Type": "application/json", "Prefer": "return=minimal"}
    if SUPABASE_KEY.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {SUPABASE_KEY}"

    unicos = {ed["chave_unica"]: ed for ed in lista if ed and ed.get("nome")}
    payload = list(unicos.values())
    print(f"Editais catalogados: {len(payload)}")
    if not payload:
        return

    hoje_str = HOJE.strftime("%Y-%m-%d")
    requests.delete(f"{SUPABASE_URL}/rest/v1/editais?status=eq.Novo&prazo_inscricao=lt.{hoje_str}", headers=headers, timeout=15)
    requests.delete(f"{SUPABASE_URL}/rest/v1/editais?status=eq.Novo&localidade=ilike.*-%20PR", headers=headers, timeout=15)
    requests.delete(f"{SUPABASE_URL}/rest/v1/editais?status=eq.Novo&localidade=ilike.*-%20RS", headers=headers, timeout=15)
    for ano in range(2018, ANO_MIN):
        requests.delete(f"{SUPABASE_URL}/rest/v1/editais?status=eq.Novo&nome=ilike.*{ano}*", headers=headers, timeout=15)

    existentes = set()
    rg = requests.get(f"{SUPABASE_URL}/rest/v1/editais?select=chave_unica", headers=headers, timeout=20)
    if rg.status_code == 200:
        existentes = {r["chave_unica"] for r in rg.json() if r.get("chave_unica")}

    novos = [it for it in payload if it["chave_unica"] not in existentes]
    if not novos:
        print("Nenhum edital inédito novo.")
        return

    rp = requests.post(f"{SUPABASE_URL}/rest/v1/editais", json=novos, headers=headers, timeout=30)
    print(f"Status Supabase: {rp.status_code} | Novos: {len(novos)}")
    if rp.status_code < 400:
        enviar_alerta_email(novos)


if __name__ == "__main__":
    print(f"Varredura Editais Hunter ({HOJE})...")
    todos = []
    todos.extend(coletar_edital_cultural())
    todos.extend(coletar_diarios_sc())
    todos.extend(coletar_plataformas_indexadas())
    salvar_no_supabase(todos)
