"""Gera data/muns.json, data/prod.json e data/meta.json.

- MAPA (muns.json): base = tabela 'Outorgas Join Brasil' do BI (data/brasil.csv, ~30,8 mil estacoes, o total da pagina
  "Outorgas Total Brasil"). Por padrao o total e IGUAL ao do BI. Para somar tambem as estacoes que existem so na
  tabela de atos (data/outorgas.csv) e ainda nao entraram na Brasil (hoje ~105 comunitarias): INCLUIR_SO_ATOS=1.
  Se data/brasil.csv nao existir, usa o metodo antigo (so a tabela de atos).
- PRODUCAO (prod.json): continua vindo da tabela de atos 'Outorgas Join Expansao' (data/outorgas.csv).
"""
import datetime as dt, json, os, sys
import pandas as pd

HOJE = pd.Timestamp(os.environ.get("HOJE") or dt.date.today().isoformat())
ANO_INI = 2019
SV = {"RADCOM": 0, "RTVD": 1, "RTRFM": 2, "GTVD": 3, "FM": 4, "OM": 4}          # servico -> coluna do mapa (metodo antigo)
TIPO = {"Rádios Comunitárias": 0, "Retransmissoras de TV": 1, "Retransmissoras de Rádios": 2,
        "Geradoras de TV": 3, "Rádios": 4}                                      # Tipo do BI -> coluna do mapa
FN = {"Comercial": 0, "Educativo": 1, "Educativo Público": 1, "Público": 2, "Comunitária": 3}
# Fases do canal que ficam FORA do mapa. Padrao: nenhuma, igual ao BI (pagina "Outorgas Total Brasil" = 30.780).
# A regra antiga da planilha excluia -C0, -C5 e CE-01; na tabela Brasil so aparecem as -C5 (405 estacoes).
# Para voltar a regra antiga: EXCLUIR_FASES='-(?:C0|C5|CE-01)$'
EXCLUIR_FASES = os.environ.get("EXCLUIR_FASES", "")
INCLUIR_SO_ATOS = os.environ.get("INCLUIR_SO_ATOS", "0") != "0"
FLAGS = {  # descricao_processos -> indicador
    "novas_rtv": "Nova Outorga de RTV", "dig": "Digitalização TVD", "rtr": "Nova Outorga de RTR",
    "tv": "Nova Outorga de TV", "radio": "Nova Outorga de Rádio", "prim": "Primarização de Outorga",
    "transf": "Transferência", "renov": "Renovação"}


def ler(caminho, **kw):
    return pd.read_csv(caminho, dtype=str, keep_default_na=False, na_values=[""], **kw) if os.path.exists(caminho) else None


def ibge7(serie):
    return serie.astype(str).str.replace(r"\.0$", "", regex=True).str[:7]


def mapa_brasil(b, d):
    """Estacoes do mapa a partir da tabela Brasil. Ano = ano do 1o DOU; sem DOU: RADCOM pelo DOU da tabela de atos
    (cnpj+municipio), demais pelo ano de funcionamento (Data Licenciamento)."""
    b = b.drop_duplicates("id").copy()
    antes = len(b)
    if EXCLUIR_FASES:
        b = b[~b["status"].fillna("").str.contains(EXCLUIR_FASES, regex=True)]
        print(f"Fases excluidas ({EXCLUIR_FASES}): {antes - len(b)} estacoes")
    desconhecido = set(b.tipo.dropna()) - set(TIPO)
    if desconhecido:
        print("AVISO: Tipo(s) novo(s) no BI, fora do mapa:", sorted(desconhecido))
    b = b[b.tipo.isin(TIPO)].copy()
    b["ibge"] = ibge7(b["ibge"])
    dou = pd.to_datetime(b.data_dou.astype(str).str[:10], format="%Y-%m-%d", errors="coerce")
    lic = pd.to_datetime(b.data_licenc.astype(str).str[:10], format="%Y-%m-%d", errors="coerce")
    if dou.notna().mean() < 0.5:
        # O BI perdeu a coluna do DOU na tabela Brasil: usa o 1o DOU do mesmo Fistel na tabela de atos (mesmo criterio do BI)
        primeira = d[d.Fistel.notna()].groupby("Fistel").dt.min()
        dou = dou.fillna(b.fistel.map(primeira))
        print(f"AVISO: data_dou ausente em data/brasil.csv; completei pelo Fistel ({int(dou.notna().sum())} estacoes com DOU).")
    # RADCOM: o BI Brasil nao traz DOU; pega a data da tabela de atos
    rc = d[d.Servico == "RADCOM"].copy()
    rc["k"] = rc.cnpj.astype(str) + "|" + ibge7(rc.Ibge)
    dou_rc = rc.groupby("k").dt.min()
    k = b.cnpj.astype(str) + "|" + b.ibge
    dou = dou.fillna(k.where(b.tipo == "Rádios Comunitárias").map(dou_rc))
    sem = dou.isna()
    ano = dou.dt.year.where(~sem, lic.dt.year)
    print(f"Mapa (Brasil): {len(b)} estacoes | ano pelo DOU: {int((~sem).sum())} | ano pelo funcionamento (sem DOU): {int(sem.sum())}")
    b["ano"] = ano.where(ano <= HOJE.year)
    b["s"] = b.tipo.map(TIPO)
    b["f"] = b.finalidade.map(FN).fillna(0).astype(int)
    b["y"] = b.ano.fillna(1900).astype(int).clip(lower=ANO_INI - 1) - (ANO_INI - 1)   # 0 = ate 2018
    return b.rename(columns={"uf": "UF", "municipio": "Municipio", "ibge": "Ibge"})[["Ibge", "UF", "Municipio", "s", "f", "y"]]


def so_nos_atos(b, d):
    """Estacoes que a tabela de atos tem e a Brasil nao: comunitarias (chave cnpj+municipio) e demais (chave Fistel,
    ultima linha de fase valida). Servem para nao perder municipios/estacoes que o BI Brasil ainda nao trouxe."""
    b = b.drop_duplicates("id")
    ib = ibge7(b["ibge"])
    # comunitarias
    rc = d[d.Servico == "RADCOM"].copy()
    rc["Ibge"] = ibge7(rc.Ibge)
    rc["k"] = rc.cnpj.astype(str) + "|" + rc.Ibge
    kb = set((b.cnpj.astype(str) + "|" + ib)[b.tipo == "Rádios Comunitárias"])
    rc = rc[~rc.k.isin(kb)].sort_values("dt").groupby("k").head(1)
    rc = rc.assign(s=0, f=3, ano=rc.dt.dt.year)
    # demais servicos
    o = d[d.Servico.isin(["FM", "OM", "RTVD", "GTVD", "RTRFM"]) & d.Fistel.notna()].copy()
    o["valido"] = ~o["Status_state"].fillna("").str.contains(r"-(?:C0|C5|CE-01)$", regex=True)
    primeira = o.groupby("Fistel").dt.min()
    v = o[o.valido].sort_values(["dt", "id"], kind="stable").groupby("Fistel").tail(1)
    v = v[~v.Fistel.isin(set(b.fistel.dropna()))].copy()
    v["Ibge"] = ibge7(v.Ibge)
    v["s"] = v.Servico.map(SV)
    v["f"] = v.Finalidade.map(FN).fillna(0).astype(int)
    v["ano"] = v.Fistel.map(primeira).dt.year
    x = pd.concat([rc[["Ibge", "UF", "Municipio", "s", "f", "ano"]], v[["Ibge", "UF", "Municipio", "s", "f", "ano"]]],
                  ignore_index=True)
    x["ano"] = x.ano.where(x.ano <= HOJE.year)
    x["y"] = x.ano.fillna(1900).astype(int).clip(lower=ANO_INI - 1) - (ANO_INI - 1)
    print(f"Somadas da tabela de atos (nao estao na Brasil): {len(x)} estacoes "
          f"({int((x.s == 0).sum())} comunitarias, {int((x.s != 0).sum())} outras)")
    return x[["Ibge", "UF", "Municipio", "s", "f", "y"]]


def mapa_antigo(d, rc_bi):
    """Metodo antigo (tabela de atos): ultima linha valida de cada Fistel + comunitarias."""
    d = d.copy()
    d["valido"] = ~d["Status_state"].fillna("").str.contains(r"-(?:C0|C5|CE-01)$", regex=True)
    primeira = d.groupby("Fistel").dt.min()
    v = d[d.valido].sort_values(["dt", "id"], kind="stable").groupby("Fistel").tail(1).copy()
    v["ano"] = v.Fistel.map(primeira).dt.year
    partes = [v[["Ibge", "UF", "Municipio", "Servico", "Finalidade", "ano"]]]
    if len(rc_bi) > 1000:
        rc = rc_bi.copy()
    else:
        rc = ler("data/fixos/radcom.csv")
        if rc is not None:
            rc = rc.rename(columns={"Município": "Municipio"})
    if rc is not None:
        rc["Servico"] = "RADCOM"
        rc["Finalidade"] = "Comunitária"
        rc["ano"] = pd.to_datetime(rc["Data_DOU_Documento"].astype(str).str[:10], format="%Y-%m-%d", errors="coerce").dt.year
        rc = rc[rc.ano.isna() | (rc.ano <= HOJE.year)]
        partes.append(rc[["Ibge", "UF", "Municipio", "Servico", "Finalidade", "ano"]])
    a = pd.concat(partes, ignore_index=True)
    a = a[a.Servico.isin(SV)].copy()
    a["s"] = a.Servico.map(SV)
    a["f"] = a.Finalidade.map(FN).fillna(0).astype(int)
    a["y"] = a.ano.fillna(1900).astype(int).clip(lower=ANO_INI - 1) - (ANO_INI - 1)
    a["Ibge"] = ibge7(a.Ibge)
    return a[["Ibge", "UF", "Municipio", "s", "f", "y"]]


def main():
    d = ler("data/outorgas.csv")
    if d is None:
        sys.exit("data/outorgas.csv nao existe. Rode extrair.py antes.")
    for obrigatoria in ("Fistel", "Ibge"):
        if obrigatoria not in d.columns:
            sys.exit(f"A coluna {obrigatoria} nao veio do BI. Sem ela nao da para contar estacoes por municipio.")
    d = d.drop_duplicates()
    d["dt"] = pd.to_datetime(d["Data_DOU_Documento"].str[:10], format="%Y-%m-%d", errors="coerce")
    d = d[d.dt.isna() | (d.dt <= HOJE)]
    for k, v in FLAGS.items():
        d[k] = d["descricao_processos"] == v

    ano_atual = HOJE.year
    anos = list(range(ANO_INI, ano_atual + 1))
    rc_bi = d[d.Servico == "RADCOM"]

    # ---------------- estacoes (mapa) ----------------
    brasil = ler("data/brasil.csv")
    if brasil is not None and len(brasil) >= 30000:
        a = mapa_brasil(brasil, d)
        if INCLUIR_SO_ATOS:
            a = pd.concat([a, so_nos_atos(brasil, d)], ignore_index=True)
    else:
        print("AVISO: data/brasil.csv ausente ou curto; usando o metodo antigo (tabela de atos).")
        a = mapa_antigo(d, rc_bi)
    pop_mun = {}
    if brasil is not None and "pop_2022" in brasil.columns:
        pm = brasil[["ibge", "pop_2022"]].dropna().drop_duplicates("ibge")
        pm["ibge"] = ibge7(pm["ibge"])
        pop_mun = {k: int(float(v)) for k, v in zip(pm["ibge"], pm["pop_2022"]) if str(v).replace(".", "", 1).isdigit()}
    muns = []
    for ib, g in a.groupby("Ibge"):
        nome = g.Municipio.dropna().mode()
        nome = nome.iloc[0] if len(nome) else ib
        if nome.isupper():
            nome = nome.title()
        cont = g.groupby(["s", "f", "y"]).size()
        muns.append([ib, g.UF.iloc[0], nome, [[int(s), int(f), int(y), int(n)] for (s, f, y), n in cont.items()]])
    muns.sort(key=lambda m: m[0])

    # ---------------- producao (evolucao e producao da SERAD) ----------------
    def serie(mask):
        s = d[mask].groupby(d.dt.dt.year).size()
        return [int(s.get(y, 0)) for y in anos]

    def mensal(x):
        g = x.groupby([x.dt.dt.year, x.dt.dt.month]).size()
        return {str(y): [int(g.get((y, m), 0)) for m in range(1, 13)] for y in anos}

    def dtfix(nome):
        t = ler(f"data/fixos/{nome}.csv")
        if t is None:
            return d.iloc[0:0]
        t["dt"] = pd.to_datetime(t["Data_DOU_Documento"].astype(str).str[:10], format="%Y-%m-%d", errors="coerce")
        return t[t.dt <= HOJE]

    rad = d[(d.Servico == "RADCOM") & (d.dt <= HOJE)] if len(rc_bi) > 1000 else dtfix("radcom")
    mig_bi = d[d.Servico.isin(["AM para FM", "OC e OT para FM"]) & (d.dt <= HOJE)]
    mig = mig_bi if len(mig_bi) > 1000 else pd.concat([dtfix("migracao_am_fm"), dtfix("migracao_oc_ot_fm")], ignore_index=True)
    P = {"novas": [["Novos canais (RTV)", mensal(d[d.novas_rtv])], ["Digitalizações (RTV e GTV)", mensal(d[d.dig])],
                   ["RTR", mensal(d[d.rtr])], ["Rádios comunitárias", mensal(rad) if len(rad) else {}],
                   ["Rádios", mensal(d[d.radio])], ["TVs (geradoras)", mensal(d[d.tv])]],
         "pos": [["Renovações", mensal(d[d.renov])], ["Transferências", mensal(d[d.transf])],
                 ["Migrações AM-FM", mensal(mig) if len(mig) else {}], ["Primarizações", mensal(d[d.prim])]]}
    ultimo_mes = int(d[d.dt.dt.year == ano_atual].dt.dt.month.max() or 0)
    prod = {"anos": anos, "nov": serie(d.novas_rtv), "dig": serie(d.dig), "P": P,
            "parcial": {"ano": ano_atual, "ate_mes": ultimo_mes}}

    # Encaminhamentos (Casa Civil): serie por ano extraida do BI da Casa Civil por extrair_casa_civil.py.
    # Se o arquivo nao existir, o painel usa os valores que a area informou (digitados no HTML).
    if os.path.exists("data/casa_civil.json"):
        try:
            cc = json.load(open("data/casa_civil.json", encoding="utf-8"))
            prod["enc"] = {"env": {k: int(v) for k, v in cc.get("enviados", {}).items()},
                           "ree": {k: int(v) for k, v in cc.get("reenvios", {}).items()},
                           "atualizado_em": cc.get("atualizado_em")}
            print("Encaminhamentos (Casa Civil) incluidos em prod.json:", cc.get("visual"))
        except Exception as e:
            print("AVISO: data/casa_civil.json ilegivel, ignorado:", e)

    ref_bi = open("data/data_bi.txt").read().strip() if os.path.exists("data/data_bi.txt") else ""
    if not ref_bi[:4].isdigit():
        ref_bi = HOJE.strftime("%Y-%m-%d")
    meta = {"data_referencia": ref_bi, "gerado_em": HOJE.strftime("%Y-%m-%d"), "linhas_bi": int(len(d)),
            "estacoes": int(len(a)), "municipios": len(muns), "anos_mapa": ["Até 2018"] + [str(y) for y in anos],
            "rtv_estacoes": int(((a.s == 1)).sum()), "com_estacoes": int(((a.s == 0)).sum())}
    # Campos que o BI nao tem. null = a pagina mostra "-". Para preencher sem mexer no codigo, crie data/fixos/impacto.json:
    #   {"municipios_cobertos": 5000, "pessoas_atendidas": 123456789, "impacto_data_referencia": "2026-11-30"}
    meta.update({"municipios_cobertos": None, "pessoas_atendidas": None, "impacto_data_referencia": None, "impacto_metodo": None})
    # ESTIMATIVA do Impacto Social: soma da populacao (Censo 2022, IBGE) dos municipios com ao menos uma estacao.
    # E um teto (o municipio todo conta, mesmo que o sinal nao chegue a toda a populacao). Usa data/fixos/impacto.json se existir.
    if pop_mun:
        com_pop = [m[0] for m in muns if m[0] in pop_mun]
        sem_pop = [m[0] for m in muns if m[0] not in pop_mun]
        meta["pessoas_atendidas"] = int(sum(pop_mun[i] for i in com_pop))
        meta["impacto_data_referencia"] = ref_bi
        meta["impacto_metodo"] = "estimativa_populacao"
        print(f"Impacto Social (estimativa): {meta['pessoas_atendidas']} pessoas em {len(com_pop)} municipios; {len(sem_pop)} municipios sem populacao no BI ficaram de fora.")
    else:
        print("AVISO: sem populacao (pop_2022) em data/brasil.csv; Impacto Social fica '-'.")
    if os.path.exists("data/fixos/impacto.json"):
        try:
            extra = json.load(open("data/fixos/impacto.json", encoding="utf-8"))
            for k in ("municipios_cobertos", "pessoas_atendidas", "impacto_data_referencia"):
                if extra.get(k) is not None:
                    meta[k] = extra[k]
                    if k == "pessoas_atendidas":
                        meta["impacto_metodo"] = None        # numero oficial informado pela area: sem a nota de estimativa
        except Exception as e:
            print("AVISO: data/fixos/impacto.json ilegivel, ignorado:", e)
    for nome, obj in (("muns", muns), ("prod", prod), ("meta", meta)):
        with open(f"data/{nome}.json", "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    print("OK", meta)


if __name__ == "__main__":
    main()
