"""Extrai os ENCAMINHAMENTOS (processos enviados e reenvios a Casa Civil) do Power BI publico da Casa Civil
(relatorio "processos_SEI_casa_civil_Externo", pagina "Processos Casa Civil").

Replica exatamente a consulta dos dois graficos da pagina (confirmado no HAR de 15/12/2026):
  - "Processos Enviados por ano": tabela 'Casa Civil Todos os Envios', Tipo Atualizado = 'Envio',   contagem de numero_processo por ano de data_envio
  - "Processos Reenvio por ano" : mesma tabela,                         Tipo Atualizado = 'Reenvio', contagem de numero_processo por ano de data_envio
  (ano > 2019, igual ao filtro dos graficos)

Saidas:
  data/casa_civil.json              {"enviados": {"2020": 90, ...}, "reenvios": {...}, "atualizado_em": ...}
  data/casa_civil/enviados.csv, reenvios.csv, log
Se algo falhar, NAO grava casa_civil.json (o painel segue com os valores anteriores).

Variaveis opcionais: CHAVE_CC, HOST_CC, ANO_MIN (padrao 2019: usa ano > ANO_MIN).
"""
import csv, datetime as dt, json, os, sys, time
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


def http(metodo, url, corpo=None, tentativas=3):
    ultimo = None
    for t in range(tentativas):
        try:
            r = requests.request(metodo, url, data=None if corpo is None else json.dumps(corpo), headers=HEADERS, timeout=120)
            print(f"  {metodo} {url.split('/public/')[0].split('//')[1]}/public/{url.split('/public/')[1][:40]} -> HTTP {r.status_code}", flush=True)
            if r.status_code == 200:
                return r.json()
            ultimo = f"HTTP {r.status_code}: {r.text[:300]}"
            if r.status_code in (400, 401, 403, 404):
                break
        except Exception as e:
            ultimo = repr(e)
            print("  erro de rede:", ultimo, flush=True)
        time.sleep(3 * (t + 1))
    raise RuntimeError(ultimo)


def nivel_ano():
    return {"HierarchyLevel": {"Expression": {"Hierarchy": {"Expression": {"PropertyVariationSource": {
        "Expression": {"SourceRef": {"Source": "c"}}, "Name": "Variation", "Property": "data_envio"}},
        "Hierarchy": "Hierarquia de datas"}}, "Level": "Ano"}}


def corpo(model_id, dataset_id, tipo, funcao):
    q = {"Version": 2,
         "From": [{"Name": "c", "Entity": "Casa Civil Todos os Envios", "Type": 0}],
         "Select": [dict(nivel_ano(), Name="Casa Civil Todos os Envios.data_envio.Variation.Hierarquia de datas.Ano",
                         NativeReferenceName="data_envio Ano"),
                    {"Aggregation": {"Expression": {"Column": {"Expression": {"SourceRef": {"Source": "c"}}, "Property": "numero_processo"}},
                                     "Function": funcao},
                     "Name": "CountNonNull(Casa Civil Todos os Envios.numero_processo)", "NativeReferenceName": "Contagem de numero_processo"}],
         "Where": [{"Condition": {"Comparison": {"ComparisonKind": 1, "Left": nivel_ano(), "Right": {"Literal": {"Value": f"{ANO_MIN}L"}}}}},
                   {"Condition": {"In": {"Expressions": [{"Column": {"Expression": {"SourceRef": {"Source": "c"}}, "Property": "Tipo Atualizado"}}],
                                         "Values": [[{"Literal": {"Value": f"'{tipo}'"}}]]}}}],
         "OrderBy": [{"Direction": 1, "Expression": nivel_ano()}]}
    cmd = {"Query": q,
           "Binding": {"Primary": {"Groupings": [{"Projections": [0, 1]}]},
                       "DataReduction": {"DataVolume": 4, "Primary": {"Window": {"Count": 1000}}}, "Version": 1},
           "ExecutionMetricsKind": 1}
    consulta = {"Query": {"Commands": [{"SemanticQueryDataShapeCommand": cmd}]}, "QueryId": ""}
    if dataset_id:
        consulta["ApplicationContext"] = {"DatasetId": dataset_id, "Sources": [{"ReportId": "b905b135-7c4a-44a3-9f8b-341ad2370ec3", "VisualId": "2aa0fdb106bebb339d2f"}]}
    return {"version": "1.0.0", "queries": [consulta], "cancelQueries": [], "modelId": model_id}


def decodificar(ds, n=2):
    """Formato compacto do BI -> lista de linhas [ano, valor]. Trata repeticao (R) e nulos (O)."""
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
    modelo = (rel.get("models") or [{}])[0]
    model_id, dataset_id = modelo.get("id"), modelo.get("dbName")
    print(f"Relatorio '{modelo.get('displayName')}' | modelId {model_id} | ultima atualizacao {modelo.get('LastRefreshTime')}", flush=True)
    if not model_id:
        sys.exit("O relatorio nao informou o modelId.")

    serie = {}
    for chave, tipo, funcao in CONSULTAS:
        j = http("POST", f"https://{host}/public/reports/querydata?synchronous=true", corpo(model_id, dataset_id, tipo, funcao))
        res = j["results"][0]["result"]["data"]
        ds = res["dsr"]["DS"][0]
        if "odata.error" in ds or "DataShapes" in res["dsr"]:
            sys.exit(f"Erro do BI em '{tipo}': {json.dumps(res['dsr'])[:400]}")
        linhas = decodificar(ds)
        serie[chave] = {num(a): num(v) for a, v in linhas if a is not None and v is not None}
        with open(f"{SAIDA}/{chave}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f); w.writerow(["ano", chave]); w.writerows(sorted(serie[chave].items()))
        print(f"  {chave}: {serie[chave]}", flush=True)

    anos = sorted(set(serie["enviados"]) | set(serie["reenvios"]))
    if len(anos) < 2:
        sys.exit(f"Resposta com menos de 2 anos ({anos}); nao gravei {DESTINO}.")
    out = {"atualizado_em": dt.date.today().isoformat(), "ultima_atualizacao_bi": modelo.get("LastRefreshTime"),
           "visual": "Processos Enviados / Reenvio por ano", "forma": "consulta-direta",
           "enviados": {str(a): serie["enviados"].get(a, 0) for a in anos},
           "reenvios": {str(a): serie["reenvios"].get(a, 0) for a in anos}}
    with open(DESTINO + ".tmp", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(DESTINO + ".tmp", DESTINO)
    print(f"OK: {DESTINO} gravado, anos {anos[0]}-{anos[-1]}")
    for t in ("enviados", "reenvios"):
        dif = {a: (v, serie[t].get(a)) for a, v in ANTIGO[t].items() if serie[t].get(a) != v}
        print(f"  {t}: {'igual ao valor antigo do painel' if not dif else 'mudou (antigo, BI): ' + str(dif)}")


if __name__ == "__main__":
    main()
