"""Extrai os ENCAMINHAMENTOS (processos enviados e reenvios a Casa Civil) do Power BI publico da Casa Civil
(relatorio "processos_SEI_casa_civil_Externo", pagina "Processos Casa Civil").

Replica a consulta dos dois graficos da pagina (confirmado no HAR de 15/12/2026):
 - "Processos Enviados por ano": tabela 'Casa Civil Todos os Envios', Tipo Atualizado = 'Envio',   contagem de numero_processo por ano de data_envio
 - "Processos Reenvio por ano" : mesma tabela,                         Tipo Atualizado = 'Reenvio', contagem de numero_processo por ano de data_envio
 (ano > 2019, igual ao filtro dos graficos)

NOVO: a mesma consulta, agora no nivel Ano > Mes da hierarquia de datas de data_envio, para o "Ritmo mensal" do painel.

Saidas:
 data/casa_civil.json   {"enviados": {"2020": 90, ...}, "reenvios": {...},
                         "enviados_mes": {"2026": [jan..dez]}, "reenvios_mes": {...}, "atualizado_em": ...}
 data/casa_civil/enviados.csv, reenvios.csv, enviados_mes.csv, reenvios_mes.csv, log.txt
Se a consulta ANUAL falhar, NAO grava casa_civil.json (o painel segue com os valores anteriores).
Se so a consulta MENSAL falhar, grava os totais anuais normalmente e avisa no log (sem as chaves *_mes).

Variaveis opcionais: CHAVE_CC, HOST_CC, ANO_MIN (padrao 2019: usa ano > ANO_MIN).
"""
import csv, datetime as dt, json, os, sys, time, unicodedata
import requests

CHAVE = os.environ.get("CHAVE_CC", "745c5cd3-b907-45dd-a5ff-4a0de0c1d6b5")
HOSTS = [os.environ["HOST_CC"]] if os.environ.get("HOST_CC") else [
    "wabi-brazil-south-b-primary-api.analysis.windows.net",
    "wabi-brazil-south-b-redirect.analysis.windows.net",
]
ANO_MIN = int(os.environ.get("ANO_MIN", "2019"))
SAIDA = "data/casa_civil"
DESTINO = "data/casa_civil.json"
HEADERS = {
    "Content-Type": "application/json;charset=UTF-8",
    "Accept": "application/json, text/plain, */*",
    "X-PowerBI-ResourceKey": CHAVE,
    "Origin": "https://app.powerbi.com",
    "Referer": "https://app.powerbi.com/",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
}

# valores que a area informou antes (so para comparar no log)
ANTIGO = {"enviados": {2020: 90, 2021: 149, 2022: 323, 2023: 363, 2024: 748, 2025: 779, 2026: 666},
          "reenvios": {2020: 58, 2021: 127, 2022: 55, 2023: 390, 2024: 77, 2025: 13, 2026: 14}}

# Function do BI: 5 = grafico "Enviados" (contagem distinta); 2 = grafico "Reenvio" (contagem)
CONSULTAS = [("enviados", "Envio", 5), ("reenvios", "Reenvio", 2)]

MESES = {"jan": 1, "fev": 2, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "mai": 5, "may": 5, "jun": 6,
         "jul": 7, "ago": 8, "aug": 8, "set": 9, "sep": 9, "out": 10, "oct": 10, "nov": 11, "dez": 12, "dec": 12}

LOG = []
def log(*a):
    msg = " ".join(str(x) for x in a)
    print(msg, flush=True)
    LOG.append(msg)


def http(metodo, url, corpo=None, tentativas=3):
    ultimo = None
    for t in range(tentativas):
        try:
            r = requests.request(metodo, url, data=None if corpo is None else json.dumps(corpo), headers=HEADERS, timeout=120)
            log(f"  {metodo} {url.split('//')[1].split('?')[0][:95]} -> HTTP {r.status_code}")
            if r.status_code == 200:
                return r.json()
            ultimo = f"HTTP {r.status_code}: {r.text[:300]}"
            if r.status_code in (400, 401, 403, 404):
                break
        except Exception as e:
            ultimo = repr(e)
            log("  erro de rede:", ultimo)
        time.sleep(3 * (t + 1))
    raise RuntimeError(ultimo)


def nivel(level):
    """Nivel da hierarquia de datas de data_envio: 'Ano' ou 'Mês'."""
    return {"HierarchyLevel": {"Expression": {"Hierarchy": {"Expression": {"PropertyVariationSource": {
        "Expression": {"SourceRef": {"Source": "c"}}, "Name": "Variation", "Property": "data_envio"}},
        "Hierarchy": "Hierarquia de datas"}}, "Level": level}}


def corpo(model_id, dataset_id, tipo, funcao, mensal=False):
    select = [dict(nivel("Ano"), Name="Casa Civil Todos os Envios.data_envio.Variation.Hierarquia de datas.Ano",
                   NativeReferenceName="data_envio Ano")]
    if mensal:
        select.append(dict(nivel("Mês"), Name="Casa Civil Todos os Envios.data_envio.Variation.Hierarquia de datas.Mês",
                           NativeReferenceName="data_envio Mês"))
    select.append({"Aggregation": {"Expression": {"Column": {"Expression": {"SourceRef": {"Source": "c"}},
                                                             "Property": "numero_processo"}}, "Function": funcao},
                   "Name": "CountNonNull(Casa Civil Todos os Envios.numero_processo)",
                   "NativeReferenceName": "Contagem de numero_processo"})
    q = {"Version": 2,
         "From": [{"Name": "c", "Entity": "Casa Civil Todos os Envios", "Type": 0}],
         "Select": select,
         "Where": [{"Condition": {"Comparison": {"ComparisonKind": 1, "Left": nivel("Ano"),
                                                 "Right": {"Literal": {"Value": f"{ANO_MIN}L"}}}}},
                   {"Condition": {"In": {"Expressions": [{"Column": {"Expression": {"SourceRef": {"Source": "c"}},
                                                                     "Property": "Tipo Atualizado"}}],
                                         "Values": [[{"Literal": {"Value": f"'{tipo}'"}}]]}}}],
         "OrderBy": [{"Direction": 1, "Expression": nivel("Ano")}]}
    cmd = {"Query": q,
           "Binding": {"Primary": {"Groupings": [{"Projections": list(range(len(select)))}]},
                       "DataReduction": {"DataVolume": 4, "Primary": {"Window": {"Count": 1000}}}, "Version": 1},
           "ExecutionMetricsKind": 1}
    consulta = {"Query": {"Commands": [{"SemanticQueryDataShapeCommand": cmd}]}, "QueryId": ""}
    if dataset_id:
        consulta["ApplicationContext"] = {"DatasetId": dataset_id, "Sources": [
            {"ReportId": "b905b135-7c4a-44a3-9f8b-341ad2370ec3", "VisualId": "2aa0fdb106bebb339d2f"}]}
    return {"version": "1.0.0", "queries": [consulta], "cancelQueries": [], "modelId": model_id}


def decodificar(ds, n=2):
    """Formato compacto do BI -> lista de linhas [col0, col1, ...]. Trata repeticao (R) e nulos (O)."""
    pH = ds.get("PH") or []
    if not pH:
        return []
    anterior, saida = [None] * n, []
    for row in pH[0].get("DM0", []):
        c, r, nulo, k, atual = list(row.get("C", [])), row.get("R", 0), row.get("\u00d8", 0), 0, []
        for i in range(n):
            if r & (1 << i):
                v = anterior[i]
            elif nulo & (1 << i):
                v = None
            else:
                v = c[k] if k < len(c) else None
                k += 1
            atual.append(v)
        anterior = atual
        saida.append(atual)
    return saida


def num(v):
    if isinstance(v, str):
        v = v.rstrip("LDM")
    return int(float(v))


def mes_num(v):
    """'janeiro' / 'jan' / 'January' / 1 / '1' -> 1..12 (ou None)."""
    if v is None:
        return None
    if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().rstrip("L").isdigit()):
        try:
            m = int(float(str(v).strip().rstrip("L")))
            return m if 1 <= m <= 12 else None
        except ValueError:
            return None
    t = unicodedata.normalize("NFKD", str(v)).encode("ascii", "ignore").decode().lower().strip()
    return MESES.get(t[:3])


def dados_da_resposta(resp):
    ds = resp["results"][0]["result"]["data"]["dsr"]["DS"][0]
    return ds


def consultar(host, model_id, dataset_id, tipo, funcao, mensal):
    url = f"https://{host}/public/reports/querydata?synchronous=true"
    resp = http("POST", url, corpo(model_id, dataset_id, tipo, funcao, mensal))
    return decodificar(dados_da_resposta(resp), 3 if mensal else 2)


def serie_anual(linhas):
    return {num(a): num(v) for a, v in linhas if a is not None and v is not None}


def serie_mensal(linhas):
    """-> {ano: [12 valores]}. Levanta ValueError se algum mes nao for reconhecido."""
    out = {}
    for a, m, v in linhas:
        if a is None or v is None:
            continue
        mm = mes_num(m)
        if mm is None:
            raise ValueError(f"mes nao reconhecido: {m!r}")
        out.setdefault(num(a), [0] * 12)[mm - 1] += num(v)
    return out


def aparar(meses_por_ano):
    """Ano corrente: corta ate o ultimo mes com dado (nao mostra meses futuros zerados)."""
    out = {}
    hoje = dt.date.today()
    for ano, arr in meses_por_ano.items():
        if ano == hoje.year:
            ult = max([i for i, x in enumerate(arr) if x] or [hoje.month - 1])
            arr = arr[: max(ult + 1, 1)]
        out[str(ano)] = arr
    return out


def gravar_csv(nome, cab, linhas):
    with open(os.path.join(SAIDA, nome), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cab)
        w.writerows(linhas)


def main():
    os.makedirs(SAIDA, exist_ok=True)
    rel, host, erros = None, None, []
    for h in HOSTS:
        try:
            rel = http("GET", f"https://{h}/public/reports/{CHAVE}/modelsAndExploration?preferReadOnlySession=true", tentativas=2)
            host = h
            break
        except RuntimeError as e:
            erros.append(f"{h}: {e}")
    if rel is None:
        sys.exit("Nao consegui abrir o relatorio:\n  " + "\n  ".join(erros))
    modelo = (rel.get("models") or [])[0]
    model_id, dataset_id = modelo.get("id"), modelo.get("dbName")
    ultima = modelo.get("LastRefreshTime")
    log(f"Relatorio '{modelo.get('displayName')}' | modelId {model_id} | ultima atualizacao {ultima}")
    if not model_id:
        sys.exit("O relatorio nao informou o modelId.")

    # 1) totais anuais (obrigatorio)
    anual = {}
    for chave, tipo, funcao in CONSULTAS:
        try:
            anual[chave] = serie_anual(consultar(host, model_id, dataset_id, tipo, funcao, False))
        except Exception as e:
            sys.exit(f"Falha na consulta anual '{chave}': {e!r}. casa_civil.json NAO foi gravado.")
        if not anual[chave]:
            sys.exit(f"Consulta anual '{chave}' veio vazia. casa_civil.json NAO foi gravado.")
        log(f"  {chave}: {dict(sorted(anual[chave].items()))}")

    # 2) mes a mes (opcional: se falhar, o painel segue so com os totais anuais)
    mensal = {}
    for chave, tipo, funcao in CONSULTAS:
        try:
            m = serie_mensal(consultar(host, model_id, dataset_id, tipo, funcao, True))
            if not m:
                raise ValueError("consulta mensal vazia")
            mensal[chave] = m
            for ano, arr in sorted(m.items()):
                ref = anual[chave].get(ano)
                nota = "" if ref is None or sum(arr) == ref else f"  (soma dos meses {sum(arr)} != total do ano {ref}: processo que aparece em meses diferentes)"
                log(f"  {chave} {ano} por mes: {arr}{nota}")
        except Exception as e:
            log(f"  AVISO: mes a mes de '{chave}' indisponivel ({e!r}). Painel fica sem o ritmo mensal.")
            mensal = {}
            break

    saida = {
        "atualizado_em": dt.date.today().isoformat(),
        "ultima_atualizacao_bi": ultima,
        "data_referencia_bi": (ultima or "")[:10] or None,
        "visual": "Processos Enviados / Reenvio por ano",
        "forma": "consulta-direta",
        "enviados": {str(a): v for a, v in sorted(anual["enviados"].items())},
        "reenvios": {str(a): v for a, v in sorted(anual["reenvios"].items())},
    }
    if mensal:
        saida["enviados_mes"] = aparar(mensal["enviados"])
        saida["reenvios_mes"] = aparar(mensal["reenvios"])
    with open(DESTINO, "w", encoding="utf-8") as f:
        json.dump(saida, f, ensure_ascii=False, indent=2)
    gravar_csv("enviados.csv", ["ano", "enviados"], sorted(anual["enviados"].items()))
    gravar_csv("reenvios.csv", ["ano", "reenvios"], sorted(anual["reenvios"].items()))
    if mensal:
        for chave in ("enviados", "reenvios"):
            gravar_csv(f"{chave}_mes.csv", ["ano", "mes", chave],
                       [(a, i + 1, v) for a, arr in sorted(mensal[chave].items()) for i, v in enumerate(arr)])
    anos = sorted(anual["enviados"])
    log(f"OK: {DESTINO} gravado, anos {anos[0]}-{anos[-1]}" + (" (com mes a mes)" if mensal else " (sem mes a mes)"))
    for chave in ("enviados", "reenvios"):
        igual = {k: v for k, v in anual[chave].items()} == ANTIGO[chave]
        log(f"  {chave}: " + ("igual ao valor antigo do painel" if igual else "DIFERENTE do valor antigo do painel"))
    with open(os.path.join(SAIDA, "log.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(LOG) + "\n")


if __name__ == "__main__":
    main()
