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
    "profice", "fac rs", "procultura", "elisabete anderle", "fluxo contínuo", "fluxo continuo"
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

    # 1. Se tem data explícita de encerramento, exige que seja hoje ou futura
    if prazo_iso:
        try:
            dt_prazo = datetime.strptime(prazo_iso, "%Y-%m-%d").date()
            return dt_prazo >= HOJE
        except ValueError:
            pass

    # 2. Bloqueia editais cuja edição no título seja de anos anteriores a 2026
    anos_antigos = [str(a) for a in range(2018, ANO_MINIMO)]
    if any(ant in tit_low for ant in anos_antigos) and not any(v in tit_low for v in ["2026", "2027"]):
        return False

    # 3. Aceita editais de 2026/2027, publicados em >= 2026, ou de fluxo contínuo
    if any(v in base for v in ["2026", "2027", "fluxo contínuo", "fluxo continuo", "inscrições abertas", "inscricoes abertas"]):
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
        r"^(governo|prefeitura|ministério|minc|fcc|funarte|sedac|seec)\s+(lança|abre|publica|divulga)\s+(o|a|os|as)?\s*"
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


def classificar_escopo_e_local(texto: str):
    t = texto.lower()
    for c in CIDADES_SC:
        if c in t:
            return "Municipal", f"{c.title()} - SC"
    for c in CIDADES_PR:
        if c in t:
            return "Municipal", f"{c.title()} - PR"
    for c in CIDADES_RS:
        if c in t:
            return "Municipal", f"{c.title()} - RS"

    if any(k in t for k in ["santa catarina", "fcc", "elisabete anderle", "pic ", "catarinense", " sc ", "/sc", "dom/sc"]):
        return "Estadual", "Santa Catarina - SC"
    if any(k in t for k in ["paraná", "parana", "profice", "seec-pr", "paranaense", " pr ", "/pr"]):
        return "Estadual", "Paraná - PR"
    if any(k in t for k in ["rio grande do sul", "sedac", "pró-cultura rs", "procultura rs", "fac rs", "gaúcho", "gaucho", " rs ", "/rs"]):
        return "Estadual", "Rio Grande do Sul - RS"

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
    if any(k in t for k in ["incentivo fiscal", "rouanet", "pic ", "profice", "lic rs"]):
        return "Incentivo Fiscal"
    return "Fomento Direto"


def montar_registro(titulo_bruto: str, texto_completo: str, link_oficial: str, orgao: str, escopo_f=None, local_f=None, prazo_forca=None, pub_ano=None):
    nome = limpar_nome_edital(titulo_bruto)
    base = f"{nome} {texto_completo}"
    prazo = prazo_forca or extrair_prazo_inscricao(base)

    if not eh_edital_vigente(nome, texto_completo, prazo, pub_ano):
        return None

    escopo, local = (escopo_f, local_f) if escopo_f else classificar_escopo_e_local(base)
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
        "prazo_inscricao": prazo,
        "tempo_execucao": extrair_tempo_execucao(base),
        "link_oficial": link_oficial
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
                pub_str = (item.findtext("pubDate") or "").strip()
                pub_ano = None
                if pub_str:
                    try:
                        pub_ano = parsedate_to_datetime(pub_str).year
                    except Exception:
                        pass

                content_el = item.find("content:encoded", ns)
                html_corpo = content_el.text if (content_el is not None and content_el.text) else (item.findtext("description") or "")
                soup = BeautifulSoup(html_corpo, "html.parser")
                texto_limpo = soup.get_text(" ", strip=True)

                if link_post and (extrair_valor_projeto(texto_limpo) == 0 or extrair_prazo_inscricao(texto_limpo) is None):
                    try:
                        r_post = requests.get(link_post, headers=HEADERS, timeout=8)
                        if r_post.status_code == 200:
                            s_post = BeautifulSoup(r_post.text, "html.parser")
                            art = s_post.select_one(".entry-content, article, main") or s_post
                            texto_limpo = art.get_text(" ", strip=True)[:6000]
                            soup = art
                    except Exception:
                        pass

                link_direto = link_post
                for a in soup.select("a[href]"):
                    href = a.get("href", "")
                    if any(dom in href for dom in [".gov.br", "prosas.com.br", "mapas.cultura", "mapascultura", ".pdf"]):
                        link_direto = href
                        break

                reg = montar_registro(titulo, texto_limpo, link_direto, orgao, pub_ano=pub_ano)
                if reg:
                    resultados.append(reg)
        except Exception as e:
            print(f"Aviso feed {url}: {e}")
    return resultados


def coletar_diarios_oficiais_sul():
    """Consulta a API aberta Querido Diário para editais culturais publicados nos Diários Oficiais de SC, PR e RS."""
    resultados = []
    desde = (HOJE - timedelta(days=45)).strftime("%Y-%m-%d")
    url_api = "https://queridodiario.ok.org.br/api/gazettes"
    params = {
        "querystring": '"edital" "cultura"',
        "published_since": desde,
        "size": 30
    }
    try:
        resp = requests.get(url_api, params=params, headers=HEADERS, timeout=18)
        if resp.status_code != 200:
            return resultados
        dados = resp.json()
        for gaz in dados.get("gazettes", []):
            uf = (gaz.get("state_code") or "").upper()
            if uf not in ["SC", "PR", "RS"]:
                continue
            cidade = (gaz.get("territory_name") or "").strip()
            excerpts = " ".join(gaz.get("excerpts") or [])
            excerpts_limpo = BeautifulSoup(excerpts, "html.parser").get_text(" ", strip=True)
            link_pdf = gaz.get("url") or ""

            # Extrai o número/título do edital dentro do trecho do Diário Oficial
            m_tit = re.search(r"(edital\s+(?:de\s+chamamento\s+p[úu]blico\s+)?n[º°o\.]?\s*[\d\./-]+[^\.\n]{10,120})", excerpts_limpo, flags=re.IGNORECASE)
            titulo_ed = m_tit.group(1).strip() if m_tit else f"Edital Cultural — Prefeitura de {cidade}/{uf}"

            reg = montar_registro(
                titulo_ed,
                f"{cidade} {uf} {excerpts_limpo}",
                link_pdf,
                f"Diário Oficial • {cidade} - {uf}",
                escopo_f="Municipal",
                local_f=f"{cidade} - {uf}",
                pub_ano=HOJE.year
            )
            if reg:
                resultados.append(reg)
    except Exception as e:
        print(f"Aviso Diários Oficiais: {e}")
    return resultados


def coletar_plataformas_oficiais_indexadas():
    """Busca oportunidades publicadas diretamente nos domínios oficiais (Prosas, Mapas Culturais, Gov.br, FCC, SEEC-PR, SEDAC-RS, Itaú Cultural)."""
    resultados = []
    consultas = [
        ('site:prosas.com.br (edital OR prêmio OR cultura OR música) 2026', "Plataforma Prosas", None, None),
        ('site:mapas.cultura.gov.br/oportunidade (edital OR prêmio OR fomento) 2026', "Mapa da Cultura / MinC", "Nacional", "Brasil"),
        ('site:mapascultura.sc.gov.br/oportunidade (edital OR prêmio OR fomento) 2026', "Mapa Cultural SC", "Estadual", "Santa Catarina - SC"),
        ('site:cultura.sc.gov.br (edital OR prêmio OR pnab) 2026', "Fundação Catarinense de Cultura (FCC)", "Estadual", "Santa Catarina - SC"),
        ('site:cultura.pr.gov.br (edital OR profice OR pnab) 2026', "Secretaria da Cultura do Paraná (SEEC-PR)", "Estadual", "Paraná - PR"),
        ('site:cultura.rs.gov.br OR site:procultura.rs.gov.br (edital OR fac OR pnab) 2026', "Cultura RS / Pró-Cultura", "Estadual", "Rio Grande do Sul - RS"),
        ('site:gov.br/cultura OR site:gov.br/funarte (edital OR prêmio OR bolsa) 2026', "MinC / Funarte", "Nacional", "Brasil"),
        ('site:itaucultural.org.br OR site:naturamusical.com.br (edital OR rumos OR seleção) 2026', "Editais Privados / Incentivados", "Nacional", "Brasil")
    ]

    for query, orgao_padrao, escopo_f, local_f in consultas:
        rss_url = f"https://news.google.com/rss/search?q={quote(query)}&hl=pt-BR&gl=BR&ceid=BR:pt-419"
        try:
            resp = requests.get(rss_url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:10]:
                titulo = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc_html = item.findtext("description") or ""
                desc = BeautifulSoup(desc_html, "html.parser").get_text(" ", strip=True)

                if " - " in titulo:
                    titulo = titulo.rsplit(" - ", 1)[0].strip()

                pub_str = (item.findtext("pubDate") or "").strip()
                pub_ano = None
                if pub_str:
                    try:
                        pub_ano = parsedate_to_datetime(pub_str).year
                    except Exception:
                        pass

                reg = montar_registro(titulo, desc, link, orgao_padrao, escopo_f, local_f, pub_ano=pub_ano)
                if reg:
                    resultados.append(reg)
        except Exception as e:
            print(f"Aviso indexação ({orgao_padrao}): {e}")
    return resultados


def enviar_alerta_email(novos_editais):
    if not novos_editais:
        return
    if not (EMAIL_USER and EMAIL_PASS and EMAIL_TO):
        print("Alerta por e-mail aguardando configuração de EMAIL_USER, EMAIL_PASS e EMAIL_TO.")
        return

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Editais Hunter: {len(novos_editais)} novo(s) edital(is) vigente(s)"
    msg["From"] = EMAIL_USER
    msg["To"] = EMAIL_TO

    itens_html = ""
    for ed in novos_editais:
        val = f"R$ {ed['valor_projeto']:,.0f}".replace(",", ".") if ed["valor_projeto"] > 0 else "Ver no edital"
        prazo = ed["prazo_inscricao"].split("-")[::-1] if ed["prazo_inscricao"] else []
        prazo_fmt = "/".join(prazo) if len(prazo) == 3 else "Vigente 2026/2027"
        itens_html += f"""
        <div style="border:1px solid #e4e4e7; border-radius:8px; padding:12px; margin-bottom:12px; font-family:Arial,sans-serif;">
          <div style="font-size:12px; color:#059669; font-weight:bold;">{ed['orgao']} • {ed['localidade']}</div>
          <div style="font-size:15px; font-weight:bold; color:#18181b; margin:4px 0;">{ed['nome']}</div>
          <div style="font-size:13px; color:#3f3f46;">
            <strong>Valor:</strong> {val} &nbsp;|&nbsp;
            <strong>Prazo:</strong> {prazo_fmt} &nbsp;|&nbsp;
            <strong>Perfil:</strong> {ed['proponente']}
          </div>
          <div style="margin-top:8px;">
            <a href="{ed['link_oficial']}" style="background:#059669; color:#fff; padding:6px 12px; text-decoration:none; border-radius:5px; font-size:12px;">Abrir Edital</a>
          </div>
        </div>
        """

    html = f"""
    <html>
      <body style="background:#f4f4f5; padding:16px; font-family:Arial,sans-serif;">
        <div style="max-width:600px; margin:auto; background:#ffffff; padding:20px; border-radius:10px;">
          <h2 style="color:#18181b; margin-top:0;">Radar Editais Hunter (Sul & Nacional)</h2>
          <p style="color:#52525b; font-size:14px;">Novas oportunidades vigentes detectadas na última varredura:</p>
          {itens_html}
          <p style="font-size:12px; color:#71717a; margin-top:16px;">
            Painel completo: <a href="https://oberdanp.github.io/editais-hunter/">oberdanp.github.io/editais-hunter</a>
          </p>
        </div>
      </body>
    </html>
    """
    msg.attach(MIMEText(html, "html", "utf-8"))

    try:
        contexto = ssl.create_default_context()
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=contexto) as server:
            server.login(EMAIL_USER, EMAIL_PASS)
            server.sendmail(EMAIL_USER, EMAIL_TO, msg.as_string())
        print(f"Alerta enviado por e-mail para {EMAIL_TO}!")
    except Exception as e:
        print(f"Erro ao enviar e-mail: {e}")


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

    unicos = {}
    for ed in lista_editais:
        if ed and ed.get("nome"):
            unicos[ed["chave_unica"]] = ed

    payload = list(unicos.values())
    print(f"Editais vigentes (2026/2027) catalogados: {len(payload)}")
    if not payload:
        return

    # Limpa apenas itens vencidos ou de anos antigos antes de gravar os novos
    hoje_str = HOJE.strftime("%Y-%m-%d")
    requests.delete(f"{SUPABASE_URL}/rest/v1/editais?status=eq.Novo&prazo_inscricao=lt.{hoje_str}", headers=headers, timeout=15)
    for ano_velho in range(2018, ANO_MINIMO):
        requests.delete(f"{SUPABASE_URL}/rest/v1/editais?status=eq.Novo&nome=ilike.*{ano_velho}*", headers=headers, timeout=15)

    existentes = set()
    resp_get = requests.get(f"{SUPABASE_URL}/rest/v1/editais?select=chave_unica", headers=headers, timeout=20)
    if resp_get.status_code == 200:
        existentes = {row["chave_unica"] for row in resp_get.json() if row.get("chave_unica")}

    novos = [item for item in payload if item["chave_unica"] not in existentes]
    if not novos:
        print("Banco atualizado (sem editais inéditos novos nesta rodada).")
        return

    resp_post = requests.post(f"{SUPABASE_URL}/rest/v1/editais", json=novos, headers=headers, timeout=30)
    print(f"Status Supabase: {resp_post.status_code} | Novos editais salvos: {len(novos)}")
    if resp_post.status_code < 400:
        enviar_alerta_email(novos)
    else:
        print("Detalhe:", resp_post.text)


if __name__ == "__main__":
    print(f"Iniciando varredura Editais Hunter Multi-Fonte ({HOJE})...")
    todos = []
    todos.extend(coletar_edital_cultural())
    todos.extend(coletar_diarios_oficiais_sul())
    todos.extend(coletar_plataformas_oficiais_indexadas())
    salvar_no_supabase(todos)
