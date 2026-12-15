"""Extrai os ENCAMINHAMENTOS (processos enviados e reenvios a Casa Civil) do Power BI publico da Casa Civil.

Como funciona (nao precisa saber os nomes de tabela/coluna de antemao):
  1. le o relatorio publico (modelsAndExploration) e descobre o modelo e todos os visuais de todas as paginas;
  2. refaz a consulta de cada visual (a mesma que o proprio relatorio faz) e grava o resultado em data/casa_civil/*.csv;
  3. grava data/casa_civil/catalogo.txt com paginas, visuais, colunas e quantidade de linhas (para conferir/ajustar);
  4. procura nos dados uma serie por ANO com "enviados" e "reenvios" e grava data/casa_civil.json.
     O gerar_json.py coloca essa serie no prod.json e o painel usa no lugar dos numeros digitados a mao.

Se o passo 4 nao achar nada confiavel, NAO grava data/casa_civil.json (o painel continua com os valores atuais)
e o script termina com erro explicando o que ver no catalogo.

Para apontar manualmente o visual/colunas certos, crie data/fixos/casa_civil_mapa.json:
  {"visual": "<trecho do nome do arquivo csv ou do titulo>", "ano": "<coluna>", "enviados": "<coluna>", "reenvios": "<coluna>"}
  (para tabela em formato longo: {"visual": "...", "ano": "...", "categoria": "<coluna>", "valor": "<coluna ou vazio=contar linhas>"})

Uso: python scripts/extrair_casa_civil.py
Variaveis opcionais: CHAVE_CC (resource key do relatorio), HOST_CC (host da API), MODEL_ID_CC, PAGINA (padrao 500),
MAX_LINHAS (padrao 200000 por visual).
"""
import csv, datetime as dt, json, os, re, sys, time, unicodedata
import requests

CHAVE = os.environ.get("CHAVE_CC", "745c5cd3-b907-45dd-a5ff-4a0de0c1d6b5")
HOSTS = [os.environ["HOST_CC"]] if os.environ.get("HOST_CC") else [
    "wabi-brazil-south-b-primary-api.analysis.windows.net",
    "wabi-brazil-south-b-redirect.analysis.windows.net",
    "api.powerbi.com",
]
PAGINA = int(os.environ.get("PAGINA", "500"))
MAX_LINHAS = int(os.environ.get("MAX_LINHAS", "200000"))
SAIDA = "data/casa_civil"
DESTINO_JSON = "data/casa_civil.json"
MAPA_MANUAL = "data/fixos/casa_civil_mapa.json"
PULAR_TIPOS = {"slicer", "textbox", "image", "shape", "actionButton", "basicShape", "pageNavigator", "bookmarkNavigator"}
HEADERS = {
    "Content-Type": "application/json;charset=UTF-8",
    "Accept": "application/json, text/plain, */*",
    "X-PowerBI-ResourceKey": CHAVE,
    "Origin": "https://app.powerbi.com",
    "Referer": "https://app.powerbi.com/",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
}
HOST = HOSTS[0]
HOJE = dt.date.today()
# valores que a area informou antes (so para comparar no log; nao interfere no resultado)
REFERENCIA = {"enviados": {2020: 90, 2021: 149, 2022: 323, 2023: 363, 2024: 748, 2025: 779, 2026: 666},
              "reenvios": {2020: 58, 2021: 127, 2022: 55, 2023: 390, 2024: 77, 2025: 13, 2026: 14}}


def norm(s):
    s = unicodedata.normalize("NFKD", str(s))
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


# ---------------------------------------------------------------- rede
def http(metodo, url, corpo=None, tentativas=4):
    ultimo = None
    for t in range(tentativas):
        try:
            r = requests.request(metodo, url, data=None if corpo is None else json.dumps(corpo), headers=HEADERS, timeout=120)
            if r.status_code == 200:
                return r.json()
            ultimo = f"HTTP {r.status_code}: {r.text[:300]}"
            if r.status_code in (400, 401, 403, 404):
                break
        except Exception as e:
            ultimo = repr(e)
        time.sleep(3 * (t + 1))
    raise RuntimeError(ultimo)


def ler_relatorio():
    """Devolve o JSON de modelsAndExploration e fixa o HOST que respondeu."""
    global HOST
    erros = []
    for h in HOSTS:
        try:
            j = http("GET", f"https://{h}/public/reports/{CHAVE}/modelsAndExploration?preferReadOnlySession=true", tentativas=2)
            HOST = h
            return j
        except RuntimeError as e:
            erros.append(f"{h}: {e}")
    raise RuntimeError("Nao consegui abrir o relatorio:\n  " + "\n  ".join(erros))


# ---------------------------------------------------------------- descoberta dos visuais
def texto_literal(expr):
    try:
        v = expr["expr"]["Literal"]["Value"]
        return v.strip("'") if isinstance(v, str) else str(v)
    except Exception:
        return ""


def listar_visuais(rel):
    """[(pagina, titulo, tipo, prototypeQuery, nomes_amigaveis)] de todos os visuais com consulta."""
    saida = []
    sec = (rel.get("exploration") or {}).get("sections") or []
    for s in sec:
        pagina = s.get("displayName") or s.get("name") or "pagina"
        for vc in s.get("visualContainers") or []:
            try:
                cfg = json.loads(vc["config"]) if isinstance(vc.get("config"), str) else (vc.get("config") or {})
            except Exception:
                continue
            sv = cfg.get("singleVisual") or {}
            tipo = sv.get("visualType", "")
            pq = sv.get("prototypeQuery")
            if not pq or tipo in PULAR_TIPOS or not pq.get("Select"):
                continue
            titulo = ""
            try:
                titulo = texto_literal(sv["vcObjects"]["title"][0]["properties"]["text"])
            except Exception:
                pass
            amigavel = {}
            for ref, p in (sv.get("columnProperties") or {}).items():
                if isinstance(p, dict) and p.get("displayName"):
                    amigavel[ref] = p["displayName"]
            saida.append((pagina, titulo or cfg.get("name", ""), tipo, pq, amigavel))
    return saida


def nome_coluna(item, amigavel):
    ref = item.get("Name") or ""
    nat = item.get("NativeReferenceName")
    for k in (ref, nat):
        if k and k in amigavel:
            return amigavel[k]
    if nat:
        return nat
    return ref.split(".")[-1] if ref else "coluna"


# ---------------------------------------------------------------- consulta e decodificacao
def corpo_consulta(pq, model_id, janela):
    q = {"Version": 2, "From": pq["From"], "Select": pq["Select"]}
    if pq.get("Where"):
        q["Where"] = pq["Where"]
    if pq.get("OrderBy"):
        q["OrderBy"] = pq["OrderBy"]
    cmd = {"Query": q,
           "Binding": {"Primary": {"Groupings": [{"Projections": list(range(len(pq["Select"])))}]},
                       "DataReduction": {"DataVolume": 3, "Primary": {"Window": janela}}, "Version": 1},
           "ExecutionMetricsKind": 1}
    return {"version": "1.0.0",
            "queries": [{"Query": {"Commands": [{"SemanticQueryDataShapeCommand": cmd}]}, "QueryId": ""}],
            "cancelQueries": [], "modelId": model_id}


def numero(v):
    """O BI as vezes manda numeros como texto com sufixo (ex.: '123L', '1.5D')."""
    if isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?[LDM]", v):
        v = v[:-1]
        return float(v) if "." in v else int(v)
    return v


def decodificar(ds, n):
    """Formato compacto (DSR) -> (linhas, tipos). tipos[i] == 7 indica coluna de data."""
    dicts = ds.get("ValueDicts", {})
    pH = ds.get("PH", [])
    if not pH:
        return [], [None] * n
    brutas = pH[0].get("DM0", [])
    esquema, anterior, saida = None, [None] * n, []
    tipos = [None] * n
    for row in brutas:
        if "S" in row:
            esquema = row["S"]
            for i, c in enumerate(esquema[:n]):
                tipos[i] = c.get("T")
        c = list(row.get("C", []))
        r, nulo, k, atual = row.get("R", 0), row.get("\u00d8", 0), 0, []
        for i in range(n):
            if r & (1 << i):
                v = anterior[i]
            elif nulo & (1 << i):
                v = None
            else:
                v = c[k] if k < len(c) else None
                k += 1
                col = esquema[i] if esquema and i < len(esquema) else {}
                if "DN" in col and v is not None:
                    d = dicts.get(col["DN"], [])
                    if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < len(d):
                        v = d[v]
            atual.append(v)
        anterior = atual
        saida.append(atual)
    return saida, tipos


def baixar_visual(pq, model_id):
    n = len(pq["Select"])
    linhas, tipos, restart, vistos = [], [None] * n, None, set()
    for pagina in range(1, 1000):
        janela = {"Count": PAGINA}
        if restart:
            janela["RestartTokens"] = restart
        j = http("POST", f"https://{HOST}/public/reports/querydata?synchronous=true", corpo_consulta(pq, model_id, janela))
        res = j["results"][0]["result"]["data"]["dsr"]
        if "DataShapes" in res:
            raise RuntimeError("erro do BI: " + json.dumps(res["DataShapes"])[:300])
        ds = res["DS"][0]
        if "odata.error" in ds:
            raise RuntimeError("erro do BI: " + json.dumps(ds["odata.error"])[:300])
        novas, tp = decodificar(ds, n)
        tipos = [a if a is not None else b for a, b in zip(tipos, tp)]
        linhas.extend(novas)
        rt = ds.get("RT")
        if not novas or len(novas) < PAGINA or ds.get("IC") or len(linhas) >= MAX_LINHAS:
            break
        if not rt:
            print("    aviso: sem marcador de proxima pagina; parei em", len(linhas), "linhas")
            break
        chave = json.dumps(rt)
        if chave in vistos:
            break
        vistos.add(chave)
        restart = rt
    return linhas, tipos


def para_texto(v, data):
    if v is None:
        return ""
    v = numero(v)
    if data and isinstance(v, (int, float)):
        return (dt.datetime(1970, 1, 1) + dt.timedelta(milliseconds=v)).strftime("%Y-%m-%d")
    if data and isinstance(v, str):
        return v[:10]
    return str(v)


def slug(s):
    return re.sub(r"[^a-z0-9]+", "_", norm_espaco(s)).strip("_")[:50] or "visual"


def norm_espaco(s):
    s = unicodedata.normalize("NFKD", str(s))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


# ---------------------------------------------------------------- consolidacao (acha enviados / reenvios por ano)
def ano_de(v, data):
    v = numero(v)
    if v is None:
        return None
    if isinstance(v, (int, float)):
        if data and v > 1e11:
            return (dt.datetime(1970, 1, 1) + dt.timedelta(milliseconds=v)).year
        return int(v) if 2000 <= v <= HOJE.year + 1 and float(v).is_integer() else None
    s = str(v).strip()
    m = re.match(r"^(\d{4})(?:\D|$)", s)
    if m and 2000 <= int(m.group(1)) <= HOJE.year + 1:
        return int(m.group(1))
    m = re.search(r"/(\d{4})\b", s)            # dd/mm/aaaa
    return int(m.group(1)) if m and 2000 <= int(m.group(1)) <= HOJE.year + 1 else None


def coluna_ano(cols, linhas, tipos):
    cand = []
    for i, c in enumerate(cols):
        anos = [ano_de(l[i], tipos[i] == 7) for l in linhas if l[i] is not None]
        if len(anos) < max(3, 0.8 * len(linhas)) or any(a is None for a in anos):
            continue
        nome = norm(c)
        pri = 0 if nome in ("ano", "anoreferencia") or nome.startswith("ano") else (1 if "data" in nome or tipos[i] == 7 else 2)
        cand.append((pri, i))
    return min(cand)[1] if cand else None


def eh_reenvio(s):
    n = norm(s)
    return "reenvi" in n or "reencaminh" in n


def eh_envio(s):
    n = norm(s)
    return not eh_reenvio(s) and ("envi" in n or "encaminh" in n)


def soma_por_ano(linhas, i_ano, tipos, i_val):
    r = {}
    for l in linhas:
        a = ano_de(l[i_ano], tipos[i_ano] == 7)
        if a is None:
            continue
        v = 1 if i_val is None else numero(l[i_val])
        if isinstance(v, (int, float)):
            r[a] = r.get(a, 0) + v
    return {a: int(round(v)) for a, v in r.items()}


def tentar(cols, linhas, tipos, mapa=None):
    """Procura serie anual. Devolve {'enviados': {...}, 'reenvios': {...}, 'forma': ...} ou None."""
    if not linhas:
        return None
    ix = {c: i for i, c in enumerate(cols)}
    if mapa:                                        # mapeamento manual
        try:
            ia = ix[mapa["ano"]]
            if mapa.get("categoria"):
                ic, iv = ix[mapa["categoria"]], ix.get(mapa.get("valor")) if mapa.get("valor") else None
                env = [l for l in linhas if eh_envio(l[ic])]
                ree = [l for l in linhas if eh_reenvio(l[ic])]
                return {"enviados": soma_por_ano(env, ia, tipos, iv), "reenvios": soma_por_ano(ree, ia, tipos, iv), "forma": "manual-longo"}
            return {"enviados": soma_por_ano(linhas, ia, tipos, ix[mapa["enviados"]]) if mapa.get("enviados") else {},
                    "reenvios": soma_por_ano(linhas, ia, tipos, ix[mapa["reenvios"]]) if mapa.get("reenvios") else {},
                    "forma": "manual-largo"}
        except KeyError as e:
            raise RuntimeError(f"casa_civil_mapa.json: coluna {e} nao existe neste visual. Colunas: {cols}")
    ia = coluna_ano(cols, linhas, tipos)
    if ia is None:
        return None
    # formato largo: colunas "enviados" e "reenvios"
    ie = [i for i, c in enumerate(cols) if eh_envio(c) and i != ia]
    ir = [i for i, c in enumerate(cols) if eh_reenvio(c) and i != ia]
    if ie or ir:
        env = soma_por_ano(linhas, ia, tipos, ie[0]) if ie else {}
        ree = soma_por_ano(linhas, ia, tipos, ir[0]) if ir else {}
        return {"enviados": env, "reenvios": ree, "forma": "largo"}
    # formato longo: uma coluna de categoria com valores "enviado"/"reenvio"
    for ic, c in enumerate(cols):
        if ic == ia:
            continue
        vals = {str(l[ic]) for l in linhas if l[ic] is not None}
        if any(eh_reenvio(v) for v in vals) and any(eh_envio(v) for v in vals):
            nums = [i for i in range(len(cols)) if i not in (ia, ic) and all(isinstance(numero(l[i]), (int, float)) or l[i] is None for l in linhas)
                    and tipos[i] != 7 and any(l[i] is not None for l in linhas)]
            iv = nums[0] if nums else None
            env = [l for l in linhas if l[ic] is not None and eh_envio(l[ic])]
            ree = [l for l in linhas if l[ic] is not None and eh_reenvio(l[ic])]
            return {"enviados": soma_por_ano(env, ia, tipos, iv), "reenvios": soma_por_ano(ree, ia, tipos, iv), "forma": "longo"}
    return None


def consolidar(conjuntos, mapa):
    """conjuntos: [(rotulo, cols, linhas, tipos)]. Escolhe o conjunto que cobre mais anos."""
    achados = []
    for rot, cols, linhas, tipos in conjuntos:
        if mapa and norm(mapa.get("visual", "")) not in norm(rot):
            continue
        try:
            r = tentar(cols, linhas, tipos, mapa)
        except RuntimeError:
            raise
        except Exception as e:
            print(f"  ({rot}: nao deu para interpretar: {e})")
            continue
        if r and (r["enviados"] or r["reenvios"]):
            anos = set(r["enviados"]) | set(r["reenvios"])
            achados.append((len(anos) + (1 if r["enviados"] and r["reenvios"] else 0), rot, r))
    if not achados:
        return None
    achados.sort(key=lambda x: -x[0])
    return achados[0][1], achados[0][2], [a[1] for a in achados[1:4]]


# ---------------------------------------------------------------- principal
def main():
    os.makedirs(SAIDA, exist_ok=True)
    for f in os.listdir(SAIDA):                      # limpa a execucao anterior
        if f.endswith(".csv") or f == "catalogo.txt":
            os.remove(os.path.join(SAIDA, f))
    rel = ler_relatorio()
    modelos = rel.get("models") or []
    model_id = int(os.environ["MODEL_ID_CC"]) if os.environ.get("MODEL_ID_CC") else (modelos[0]["id"] if modelos else None)
    if model_id is None:
        sys.exit("O relatorio nao informou o modelId. Informe MODEL_ID_CC.")
    visuais = listar_visuais(rel)
    print(f"Relatorio aberto em {HOST}; modelId {model_id}; {len(visuais)} visuais com consulta.", flush=True)
    if not visuais:
        sys.exit("Nenhum visual com consulta encontrado no relatorio (a resposta nao trouxe 'exploration').")

    catalogo, conjuntos, usados = [], [], {}
    for pagina, titulo, tipo, pq, amigavel in visuais:
        cols = [nome_coluna(it, amigavel) for it in pq["Select"]]
        rot = f"{slug(pagina)}__{slug(titulo or tipo)}"
        usados[rot] = usados.get(rot, 0) + 1
        if usados[rot] > 1:
            rot += f"_{usados[rot]}"
        try:
            linhas, tipos = baixar_visual(pq, model_id)
        except Exception as e:
            catalogo.append(f"[ERRO] {rot} | pagina='{pagina}' tipo={tipo} | {str(e)[:200]}")
            print("  falhou:", rot, str(e)[:160], flush=True)
            continue
        with open(f"{SAIDA}/{rot}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for l in linhas:
                w.writerow([para_texto(v, tipos[i] == 7) for i, v in enumerate(l)])
        catalogo.append(f"{rot}.csv | pagina='{pagina}' titulo='{titulo}' tipo={tipo} | {len(linhas)} linhas | colunas: {cols}")
        print(f"  {rot}: {len(linhas)} linhas", flush=True)
        conjuntos.append((rot, cols, linhas, tipos))
    open(f"{SAIDA}/catalogo.txt", "w", encoding="utf-8").write(
        f"Relatorio {CHAVE} | {dt.date.today()} | host {HOST} | modelId {model_id}\n\n" + "\n".join(catalogo) + "\n")

    mapa = None
    if os.path.exists(MAPA_MANUAL):
        mapa = json.load(open(MAPA_MANUAL, encoding="utf-8"))
        print("Usando mapeamento manual:", mapa)
    r = consolidar(conjuntos, mapa)
    if not r:
        sys.exit("Baixei os visuais (veja data/casa_civil/catalogo.txt), mas nao achei uma serie anual de enviados/reenvios. "
                 "Crie data/fixos/casa_civil_mapa.json apontando o visual e as colunas (formato no topo de scripts/extrair_casa_civil.py). "
                 "data/casa_civil.json NAO foi gravado; o painel segue com os valores atuais.")
    rot, serie, outros = r
    anos = sorted(set(serie["enviados"]) | set(serie["reenvios"]))
    if len(anos) < 2:
        sys.exit(f"O visual '{rot}' so traz {len(anos)} ano(s): {anos}. Pouco para ser a serie de encaminhamentos. Veja o catalogo e use o mapeamento manual.")
    out = {"atualizado_em": dt.date.today().isoformat(), "visual": rot, "forma": serie["forma"],
           "enviados": {str(a): serie["enviados"].get(a, 0) for a in anos},
           "reenvios": {str(a): serie["reenvios"].get(a, 0) for a in anos}}
    tmp = DESTINO_JSON + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(tmp, DESTINO_JSON)
    print(f"OK: serie vinda de '{rot}' ({serie['forma']}), anos {anos[0]}-{anos[-1]}")
    for tipo in ("enviados", "reenvios"):
        dif = {a: (REFERENCIA[tipo][a], out[tipo].get(str(a))) for a in REFERENCIA[tipo] if REFERENCIA[tipo][a] != out[tipo].get(str(a))}
        print(f"  {tipo}: {'igual ao valor antigo do painel' if not dif else 'diferencas (antigo, BI): ' + str(dif)}")
    if outros:
        print("  outros visuais que tambem pareciam serie anual:", outros)


if __name__ == "__main__":
    main()
