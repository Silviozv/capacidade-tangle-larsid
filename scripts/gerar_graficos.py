"""
Gera os gráficos (graficos/*.png) e as tabelas-resumo (resultados/resumo.md)
a partir dos CSVs em resultados/.

  python3 scripts/gerar_graficos.py

Lê todas as execuções:
  resultados/t1/t1_*/patamares.csv   T1 (escalonamento de nós, sem carga)
  resultados/t2/t2_*/patamares.csv   T2/T3 (carga). Execuções com um N só entram no T2;
                                     com vários N, no T3. Se o mesmo (N, taxa) aparece em
                                     mais de uma execução, vale a mais recente.
Cada execução é atribuída a um perfil de hardware pela máquina registrada no
meta.json (larsid01 a larsid16 = perfil A, larsid17 a larsid22 = perfil B).
Os gráficos de cada teste usam o perfil A; os do perfil B entram na comparação
entre perfis (graficos/perfis_*.png).

Precisa de: matplotlib e pandas.
"""

import glob
import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES = os.path.join(RAIZ, "resultados")
GRAF = os.path.join(RAIZ, "graficos")

# Cores: uma por série, sempre na mesma ordem, e cores de texto e grade
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600"]
TEXTO = "#191919"
TEXTO_2 = "#666666"
GRADE = "#e6e6e6"
REFERENCIA = "#999999"

# Estilo comum a todos os gráficos
plt.rcParams.update({
    "figure.figsize": (7, 4), "figure.dpi": 150, "savefig.dpi": 150,
    "font.size": 10, "axes.titlesize": 12, "axes.titleweight": "bold", "axes.titlelocation": "left",
    "axes.edgecolor": "#cccccc", "axes.labelcolor": TEXTO_2, "xtick.color": TEXTO_2,
    "ytick.color": TEXTO_2, "text.color": TEXTO, "axes.grid": True, "axes.grid.axis": "y",
    "grid.color": GRADE, "grid.linewidth": 0.8, "axes.spines.top": False, "axes.spines.right": False,
    "lines.linewidth": 1.6, "lines.markersize": 6, "legend.frameon": False,
})


NOME_PERFIL = {"A": "Perfil A (Ryzen 5, 12 threads)", "B": "Perfil B (i3, 4 threads)"}


def perfil_de(hostname):
    """Perfil de hardware pelo nome da máquina (inventário de dezembro de 2026)."""
    try:
        return "A" if int(hostname.replace("larsid", "")) <= 16 else "B"
    except ValueError:
        return "?"


def ler(padrao):
    """Junta todos os CSVs que casam com o padrão. Guarda de qual execução
    veio cada linha, a data do arquivo (para escolher a mais recente), a
    máquina e o perfil de hardware (lidos do meta.json da execução)."""
    partes = []
    for caminho in sorted(glob.glob(padrao)):
        df = pd.read_csv(caminho)
        pasta = os.path.dirname(caminho)
        with open(os.path.join(pasta, "meta.json"), encoding="utf-8") as f:
            maquina = json.load(f)["maquina"]
        df["execucao"] = os.path.basename(pasta)
        df["mtime"] = os.path.getmtime(caminho)
        df["maquina"] = maquina["hostname"]
        df["perfil"] = perfil_de(maquina["hostname"])
        df["mem_total_mb"] = maquina["mem_total_mb"]
        partes.append(df)
    return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()


def linha(ax, x, y, cor, rotulo=None, rotulo_final=True):
    """Desenha uma série com marcadores e escreve o nome dela no último ponto."""
    ax.plot(x, y, color=cor, marker="o", markeredgecolor="white", markeredgewidth=1.2,
            label=rotulo, zorder=3)
    if rotulo and rotulo_final and len(x):
        ax.annotate(rotulo, (list(x)[-1], list(y)[-1]), xytext=(6, 0), textcoords="offset points",
                    va="center", color=TEXTO, fontsize=9)


def salvar(fig, nome, nota=None):
    """Salva o PNG em graficos/, com uma nota opcional no rodapé."""
    if nota:
        fig.text(0.01, 0.01, nota, fontsize=8, color=TEXTO_2, ha="left", va="bottom")
    fig.tight_layout(rect=(0, 0.04 if nota else 0, 1, 1))
    caminho = os.path.join(GRAF, nome)
    fig.savefig(caminho, facecolor="white")
    plt.close(fig)
    print(f"  {os.path.relpath(caminho, RAIZ)}")


def fmt(v, casas=1):
    """Número no formato brasileiro (1.234,5); "–" se vazio."""
    if pd.isna(v):
        return "–"
    return f"{v:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


# Como cada veredito aparece nas tabelas
VEREDITO = {"estavel": "estável", "instavel": "instável", "saturado": "**saturado**",
            "interrompido": "interrompido"}


# =====================================================================
# T1
# =====================================================================

def t1(md):
    """Gráficos e tabela do T1 (uma linha por quantidade de nós)."""
    df = ler(os.path.join(RES, "t1", "t1_*", "patamares.csv"))
    if df.empty:
        return
    df = df[df.perfil == "A"]
    if df.empty:
        return
    # Se o mesmo N aparece em mais de uma execução, fica a mais recente
    df = df.sort_values("mtime").drop_duplicates("n_nos", keep="last").sort_values("n_nos")
    ram_gb = df.mem_total_mb.iloc[0] / 1024
    estavel = df[df.veredito == "estavel"]
    n = df.n_nos

    # Memória total da Tangle
    fig, ax = plt.subplots()
    linha(ax, n, df.mem_tangle_media_mb / 1024, SERIES[0])
    ax.axhline(ram_gb, color=REFERENCIA, linestyle="--", linewidth=1)
    ax.annotate(f"RAM da máquina ({fmt(ram_gb)} GB)", (n.min(), ram_gb), xytext=(0, 4),
                textcoords="offset points", color=TEXTO_2, fontsize=9)
    for _, r in df[df.veredito != "estavel"].iterrows():
        ax.annotate(f"{VEREDITO.get(r.veredito, r.veredito).strip('*')}: usou swap", (r.n_nos, r.mem_tangle_media_mb / 1024), xytext=(-8, 8),
                    textcoords="offset points", ha="right", color=TEXTO, fontsize=9)
    ax.set(title="T1 · Memória usada pela Tangle (sem carga)", xlabel="Nós Hornet na máquina",
           ylabel="Memória (GB)", ylim=(0, ram_gb * 1.12))
    salvar(fig, "t1_memoria.png", "larsid01 (Ryzen 5 PRO 5650G, 12 threads); nós + 1 coordenador, malha completa")

    # Memória por container
    fig, ax = plt.subplots()
    linha(ax, n, df.mem_por_no_mb, SERIES[0])
    ax.set(title="T1 · Memória por container (cresce com o número de peers)",
           xlabel="Nós Hornet na máquina", ylabel="MB por container", ylim=(0, None))
    salvar(fig, "t1_memoria_por_no.png")

    # CPU
    fig, ax = plt.subplots()
    linha(ax, n, df.cpu_host_media, SERIES[0])
    ax.set(title="T1 · CPU da máquina (sem carga)", xlabel="Nós Hornet na máquina",
           ylabel="CPU média (%)", ylim=(0, None))
    salvar(fig, "t1_cpu.png", "Média da máquina inteira (12 threads = 100 %)")

    # Subida
    fig, ax = plt.subplots()
    linha(ax, n, df.subida_s / 60, SERIES[0])
    ax.set(title="T1 · Tempo para subir a Tangle", xlabel="Nós Hornet na máquina",
           ylabel="Minutos", ylim=(0, None))
    salvar(fig, "t1_subida.png", "Inclui configuração, identidades P2P, snapshot e espera até todos ficarem saudáveis")

    md.append("## T1 · Escalonamento de nós (sem carga)\n")
    md.append(f"Maior N estável: **{int(estavel.n_nos.max())}**\n")
    md.append("| Nós | Veredito | Memória Tangle (GB) | MB/container | CPU máquina (%) | Latência API (ms) | Subida (s) |")
    md.append("|---:|---|---:|---:|---:|---:|---:|")
    for _, r in df.iterrows():
        md.append(f"| {r.n_nos} | {VEREDITO.get(r.veredito, r.veredito)} | {fmt(r.mem_tangle_media_mb / 1024, 2)} | "
                  f"{fmt(r.mem_por_no_mb)} | {fmt(r.cpu_host_media)} | {fmt(r.latencia_mediana_ms, 0)} | "
                  f"{int(r.subida_s)} |")
    md.append("")


# =====================================================================
# T2 / T3
# =====================================================================

def t2_t3(md):
    """Gráficos e tabelas do T2 e do T3 (uma linha por N x taxa)."""
    df = ler(os.path.join(RES, "t2", "t2_*", "patamares.csv"))
    if df.empty:
        return
    # Execução com um N só = T2; com vários N = T3. Repetições: fica a mais recente.
    df = df[(df.perfil == "A")].dropna(subset=["taxa_alvo"])
    if df.empty:
        return
    n_por_exec = df.groupby("execucao").n_nos.nunique()
    df["teste"] = df.execucao.map(lambda e: "T3" if n_por_exec[e] > 1 else "T2")
    df = df.sort_values("mtime").drop_duplicates(["n_nos", "taxa_alvo"], keep="last")
    df = df.sort_values(["n_nos", "taxa_alvo"])

    t2 = df[df.teste == "T2"]
    if not t2.empty:
        n2 = int(t2.n_nos.iloc[0])
        d = t2[t2.n_nos == n2]
        sat = d[d.veredito == "saturado"]

        # Vazão: mensagens aceitas x pedidas (a diagonal é o ideal)
        fig, ax = plt.subplots()
        lim = d.taxa_alvo.max() * 1.05
        ax.plot([0, lim], [0, lim], color=REFERENCIA, linestyle="--", linewidth=1)
        ax.annotate("ideal (aceitas = pedidas)", (lim * 0.7, lim * 0.7), xytext=(-6, 4),
                    textcoords="offset points", color=TEXTO_2, fontsize=9, ha="right", va="bottom")
        linha(ax, d.taxa_alvo, d.aceitas_por_s_media, SERIES[0])
        for _, r in sat.iterrows():
            ax.annotate(f"saturado: só {fmt(r.aceitas_por_s_media, 0)} msg/s aceitas",
                        (r.taxa_alvo, r.aceitas_por_s_media), xytext=(-10, -45),
                        textcoords="offset points", ha="right", va="top", color=TEXTO, fontsize=9,
                        arrowprops={"arrowstyle": "-", "color": TEXTO_2, "linewidth": 0.8})
        ax.set(title=f"T2 · Vazão com {n2} nós", xlabel="Taxa pedida (msg/s)",
               ylabel="Mensagens aceitas (msg/s)", xlim=(0, lim), ylim=(0, lim))
        salvar(fig, "t2_vazao.png", "Mensagens de dados (indexation, 256 bytes), PoW feito pelos nós")

        # CPU da máquina
        fig, ax = plt.subplots()
        linha(ax, d.taxa_alvo, d.cpu_host_media, SERIES[0])
        ax.set(title=f"T2 · CPU da máquina com {n2} nós", xlabel="Taxa pedida (msg/s)",
               ylabel="CPU média (%)", ylim=(0, 105))
        salvar(fig, "t2_cpu.png", "Média da máquina inteira (12 threads = 100 %)")

        # Tempo de resposta do POST (escala log: vai de dezenas a milhares de ms)
        fig, ax = plt.subplots()
        linha(ax, d.taxa_alvo, d.post_p50_ms, SERIES[0], "mediana")
        linha(ax, d.taxa_alvo, d.post_p95_ms, SERIES[1], "p95")
        ax.set_yscale("log")
        ax.set_yticks([20, 50, 100, 200, 500, 1000, 2000, 5000, 10000])
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt(v, 0)))
        ax.yaxis.set_minor_formatter(FuncFormatter(lambda v, _: ""))
        ax.set_ylim(20, max(200, d.post_p95_ms.max() * 1.6))
        ax.set(title=f"T2 · Tempo de resposta do envio (POST) com {n2} nós",
               xlabel="Taxa pedida (msg/s)", ylabel="ms (escala log)")
        ax.legend(loc="upper left")
        salvar(fig, "t2_latencia_post.png")

        # Tempo até a confirmação por um milestone
        fig, ax = plt.subplots()
        linha(ax, d.taxa_alvo, d.conf_p50_s, SERIES[0], "mediana")
        linha(ax, d.taxa_alvo, d.conf_p95_s, SERIES[1], "p95")
        ax.set(title=f"T2 · Tempo até a confirmação com {n2} nós", xlabel="Taxa pedida (msg/s)",
               ylabel="Segundos", ylim=(0, None))
        ax.legend(loc="upper left")
        salvar(fig, "t2_confirmacao.png", "Coordenador emite um milestone a cada 10 s")

        md.append(f"## T2 · Carga progressiva com {n2} nós\n")
        tabela_carga(md, d)

    t3 = df[df.teste == "T3"]
    if not t3.empty:
        # Vazão: uma linha por quantidade de nós
        ns = sorted(t3.n_nos.unique())
        fig, ax = plt.subplots()
        lim = t3.taxa_alvo.max() * 1.05
        ax.plot([0, lim], [0, lim], color=REFERENCIA, linestyle="--", linewidth=1)
        for i, n in enumerate(ns[:len(SERIES)]):
            d = t3[t3.n_nos == n]
            linha(ax, d.taxa_alvo, d.aceitas_por_s_media, SERIES[i], f"{n} nós")
        ax.legend(loc="upper left")
        ax.set(title="T3 · Vazão por quantidade de nós", xlabel="Taxa pedida (msg/s)",
               ylabel="Mensagens aceitas (msg/s)", xlim=(0, lim * 1.12), ylim=(0, lim))
        salvar(fig, "t3_vazao.png", "Linha tracejada: ideal (aceitas = pedidas)")

        # Maior taxa estável para cada quantidade de nós
        maior = (t3[t3.veredito == "estavel"].groupby("n_nos").taxa_alvo.max()
                 .reindex(ns).fillna(0))
        fig, ax = plt.subplots()
        ax.set_axisbelow(True)   # grade atrás das barras
        barras = ax.bar([str(n) for n in ns], maior.values, color=SERIES[0], width=0.55)
        for b, v in zip(barras, maior.values):
            ax.annotate(fmt(v, 0), (b.get_x() + b.get_width() / 2, v), xytext=(0, 3),
                        textcoords="offset points", ha="center", color=TEXTO, fontsize=9)
        ax.set(title="T3 · Maior taxa estável por quantidade de nós", xlabel="Nós Hornet na máquina",
               ylabel="msg/s")
        salvar(fig, "t3_capacidade.png", "Maior taxa testada em que o patamar foi estável "
               "(o limite real fica entre ela e a próxima taxa testada)")

        # CPU da máquina com a mesma taxa, para cada N: mostra o custo de cada nó a mais
        taxas_comuns = [t for t in sorted(t3.taxa_alvo.unique())
                        if (t3[t3.taxa_alvo == t].veredito != "saturado").sum() >= 3][:len(SERIES)]
        if taxas_comuns:
            fig, ax = plt.subplots()
            for i, taxa in enumerate(taxas_comuns):
                d = t3[(t3.taxa_alvo == taxa) & (t3.veredito != "saturado")].sort_values("n_nos")
                linha(ax, d.n_nos, d.cpu_host_media, SERIES[i], f"{fmt(taxa, 0)} msg/s")
            ax.set(title="T3 · CPU da máquina com a mesma carga", xlabel="Nós Hornet na máquina",
                   ylabel="CPU média (%)", ylim=(0, 105), xlim=(0, max(ns) * 1.15))
            ax.legend(loc="upper left")
            salvar(fig, "t3_cpu.png", "Só patamares não saturados. Cada mensagem é processada por todos os nós.")

        md.append("## T3 · Nós × carga\n")
        md.append("| Nós | Maior taxa estável (msg/s) | Vazão máxima medida (msg/s) |")
        md.append("|---:|---:|---:|")
        for n in ns:
            d = t3[t3.n_nos == n]
            md.append(f"| {n} | {fmt(maior[n], 0)} | {fmt(d.aceitas_por_s_media.max(), 0)} |")
        md.append("")
        for n in ns:
            md.append(f"### {n} nós\n")
            tabela_carga(md, t3[t3.n_nos == n])


# =====================================================================
# Comparação entre perfis
# =====================================================================

def perfis(md):
    """Compara os perfis A e B: T1 (CPU e memória sem carga) e maior taxa
    estável por quantidade de nós (todas as execuções de carga do perfil)."""
    t1 = ler(os.path.join(RES, "t1", "t1_*", "patamares.csv"))
    carga = ler(os.path.join(RES, "t2", "t2_*", "patamares.csv"))
    presentes = set(t1.get("perfil", pd.Series(dtype=str))) | set(carga.get("perfil", pd.Series(dtype=str)))
    if "B" not in presentes:
        return
    md.append("## Comparação entre perfis\n")
    ordem = [p for p in ("A", "B") if p in presentes]

    if not t1.empty:
        t1 = (t1.sort_values("mtime").drop_duplicates(["perfil", "n_nos"], keep="last")
              .sort_values(["perfil", "n_nos"]))
        # CPU sem carga
        fig, ax = plt.subplots()
        for i, p in enumerate(ordem):
            d = t1[t1.perfil == p]
            if not d.empty:
                linha(ax, d.n_nos, d.cpu_host_media, SERIES[i], NOME_PERFIL[p], rotulo_final=False)
        ax.set(title="T1 · CPU da máquina sem carga, por perfil", xlabel="Nós Hornet na máquina",
               ylabel="CPU média (%)", ylim=(0, 105))
        ax.legend(loc="upper left")
        salvar(fig, "perfis_t1_cpu.png", "Média da máquina inteira (100 % = todas as threads)")

        # Memória sem carga
        fig, ax = plt.subplots()
        for i, p in enumerate(ordem):
            d = t1[t1.perfil == p]
            if not d.empty:
                linha(ax, d.n_nos, d.mem_tangle_media_mb / 1024, SERIES[i], NOME_PERFIL[p],
                      rotulo_final=False)
        ax.set(title="T1 · Memória usada pela Tangle, por perfil", xlabel="Nós Hornet na máquina",
               ylabel="Memória (GB)", ylim=(0, None))
        ax.legend(loc="upper left")
        salvar(fig, "perfis_t1_memoria.png")

        md.append("### T1 · Maior N estável sem carga\n")
        md.append("| Perfil | Máquina | Maior N estável | Primeiro N não estável |")
        md.append("|---|---|---:|---|")
        for p in ordem:
            d = t1[t1.perfil == p]
            if d.empty:
                continue
            est = d[d.veredito == "estavel"].n_nos
            nao = d[d.veredito != "estavel"]
            prim = (f"{int(nao.n_nos.min())} ({VEREDITO.get(nao.iloc[0].veredito, nao.iloc[0].veredito)})"
                    if not nao.empty else "–")
            md.append(f"| {p} | {', '.join(sorted(d.maquina.unique()))} | "
                      f"{int(est.max()) if not est.empty else '–'} | {prim} |")
        md.append("")

    if not carga.empty:
        carga = (carga.dropna(subset=["taxa_alvo"]).sort_values("mtime")
                 .drop_duplicates(["perfil", "n_nos", "taxa_alvo"], keep="last"))
        maior = (carga[carga.veredito == "estavel"].groupby(["perfil", "n_nos"]).taxa_alvo.max()
                 .unstack(0))
        fig, ax = plt.subplots()
        for i, p in enumerate(ordem):
            if p in maior:
                d = maior[p].dropna()
                linha(ax, d.index, d.values, SERIES[i], NOME_PERFIL[p], rotulo_final=False)
        ax.set(title="Maior taxa estável por quantidade de nós, por perfil",
               xlabel="Nós Hornet na máquina", ylabel="msg/s", ylim=(0, None))
        ax.legend(loc="upper right")
        salvar(fig, "perfis_capacidade.png", "Maior taxa testada em que o patamar foi estável")

        md.append("### Carga · Maior taxa estável (msg/s)\n")
        md.append("| Nós | " + " | ".join(f"Perfil {p}" for p in ordem) + " |")
        md.append("|---:|" + "---:|" * len(ordem))
        for n in sorted(carga.n_nos.unique()):
            vals = [fmt(maior[p].get(n), 0) if p in maior else "–" for p in ordem]
            md.append(f"| {int(n)} | " + " | ".join(vals) + " |")
        md.append("")


def tabela_carga(md, d):
    """Tabela Markdown de uma escada de carga (uma linha por taxa)."""
    md.append("| Taxa pedida | Veredito | Aceitas (msg/s) | Falhas (%) | POST mediana (ms) | POST p95 (ms) | "
              "Confirmação mediana (s) | CPU máquina (%) |")
    md.append("|---:|---|---:|---:|---:|---:|---:|---:|")
    for _, r in d.iterrows():
        md.append(f"| {fmt(r.taxa_alvo, 0)} | {VEREDITO.get(r.veredito, r.veredito)} | "
                  f"{fmt(r.aceitas_por_s_media)} | {fmt(r.falhas_pct)} | {fmt(r.post_p50_ms, 0)} | "
                  f"{fmt(r.post_p95_ms, 0)} | {fmt(r.conf_p50_s)} | {fmt(r.cpu_host_media)} |")
    md.append("")


def main():
    """Gera todos os gráficos e o resultados/resumo.md."""
    os.makedirs(GRAF, exist_ok=True)
    md = ["# Resumo dos resultados", "",
          "Gerado por `scripts/gerar_graficos.py` a partir dos CSVs em `resultados/`.", ""]
    print("Gráficos:")
    t1(md)
    t2_t3(md)
    perfis(md)
    with open(os.path.join(RES, "resumo.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print("Tabelas: resultados/resumo.md")


if __name__ == "__main__":
    main()
