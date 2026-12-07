#!/usr/bin/env python3
"""
T2/T3 - Carga progressiva de mensagens.

Mede quantas mensagens por segundo a Tangle suporta.
  T2: um N só (padrão 8 nós), com a taxa subindo
  T3: o mesmo para vários N (--nos 4 16 48 96)

Executado na máquina do laboratório, em segundo plano, junto com o remoto_t1.py,
de onde reaproveita a subida da Tangle, as medições e os critérios.
É enviado e iniciado pelo teste_carga.py, a partir da máquina local.

Para cada N:
  1. sobe uma Tangle nova com N nós + coordenador e espera 30 s
  2. para cada taxa (1, 2, 5, 10... mensagens por segundo), durante 5 min:
       - o gerador envia mensagens de dados (tipo indexation, sem tokens)
         por POST /api/v1/messages, em ritmo constante, alternando entre os nós.
         O nó escolhe os parents e faz o PoW.
       - algumas mensagens (~5 por segundo) são acompanhadas até serem
         confirmadas por um milestone, para medir o tempo de confirmação
       - as medições do T1 continuam (máquina, containers, API dos nós)
  3. veredito de cada taxa; na primeira taxa saturada, passa ao próximo N

O gerador roda na mesma máquina que os nós. A CPU dele é medida à parte
(cpu_gerador_pct), separando o custo do gerador do custo da Tangle.

Problemas de carga (somam-se aos de sincronia e hardware do T1):
  carga_erros    mais de 5 % dos envios com erro ou timeout
  carga_vazao    mensagens aceitas abaixo de 90 % da taxa pedida
  carga_fila     o gerador teve de descartar envios (fila com mais de 5 s de mensagens)
  conf_lenta     p95 do tempo de confirmação > 3 intervalos do coordenador + 10 s,
                 ou alguma mensagem acompanhada não confirmou em 6 intervalos + 30 s

Veredito por taxa:
  saturado  >= 25 % das amostras com problema de sincronia ou de carga (ou memória crítica)
  instavel  alguma amostra com esses problemas, ou >= 25 % com alerta de hardware
  estavel   nenhum dos anteriores

Saída em resultados/t2_<nome>/:
  patamares.csv   uma linha por N x taxa (a tabela principal)
  carga.csv       amostras do gerador (enviadas, aceitas, tempos)
  meta.json, host.csv, containers.csv, nos.csv, subida_N<n>.log  (como no T1)
"""

import argparse
import csv
import json
import os
import queue
import random
import signal
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import remoto_t1 as base  # noqa: E402

# A Tangle deste teste usa outro nome (t2-node0..., rede t2-net), para não se
# confundir com a do T1
base.PREFIXO = "t2"
base.REDE = "t2-net"
base.ROTULO = "tcc.tangle=t2"

DIR = base.DIR
PIDFILE = os.path.join(DIR, "t2.pid")

# Limites dos critérios de carga (explicados no início do arquivo)
ERROS_MAX = 0.05
VAZAO_MIN = 0.90
FILA_MAX_S = 5            # segundos de mensagens na fila do gerador
TRABALHADORES_MAX = 256   # threads que fazem os POST
CONF_ACOMPANHADAS_S = 5   # mensagens acompanhadas até a confirmação, por segundo
TIMEOUT_POST = 10         # segundos

PROBLEMAS_CARGA = ["carga_erros", "carga_vazao", "carga_fila", "conf_lenta"]
SINC_OU_CARGA = base.PROBLEMAS_SINC + PROBLEMAS_CARGA


def log(msg):
    base.log(msg)


def pct(valores, p):
    """Percentil p (ex.: 50 = mediana, 95 = p95) de uma lista."""
    if not valores:
        return None
    v = sorted(valores)
    return round(v[min(len(v) - 1, int(p / 100 * len(v)))], 1)


# =====================================================================
# Gerador de carga
# =====================================================================

class Gerador:
    """Envia mensagens a uma taxa constante, alternando entre os nós.

    Não espera a resposta de uma mensagem para mandar a próxima (malha aberta):
    se o nó ficar lento, as mensagens continuam chegando no mesmo ritmo, como
    aconteceria com vários clientes reais. Para isso usa três tipos de thread:
      _agendar      1 thread: coloca na fila um envio a cada 1/taxa segundos
      _trabalhar    várias: tiram da fila e fazem o POST
      _acompanhar   1 thread: consulta as mensagens acompanhadas até confirmarem
    Os contadores ficam em self.j (desde a última amostra) e self.total (taxa inteira).
    """

    def __init__(self, ips, taxa, tam_dados, coo_s):
        self.urls = [f"http://{ip}:14265/api/v1" for ip in ips]
        self.taxa = taxa
        self.tam_dados = tam_dados
        self.limite_conf = 6 * coo_s + 30
        self.fila = queue.Queue()
        self.parar_envio = threading.Event()
        self.parar_tudo = threading.Event()
        self.lock = threading.Lock()
        self.acompanhar_cada = max(1, round(taxa / CONF_ACOMPANHADAS_S))   # acompanha 1 a cada X
        self.pendentes = {}            # message_id -> (t_envio, url)
        self._zerar_janela()
        self.total = {"enviadas": 0, "aceitas": 0, "falhas": 0, "descartadas": 0,
                      "confirmadas": 0, "nao_confirmadas": 0, "pendentes_no_fim": 0}
        self.t_janela = time.time()
        n_trab = min(TRABALHADORES_MAX, max(8, int(taxa * 2)))
        self.threads = [threading.Thread(target=self._agendar, daemon=True),
                        threading.Thread(target=self._acompanhar, daemon=True)]
        self.threads += [threading.Thread(target=self._trabalhar, daemon=True) for _ in range(n_trab)]
        self.n_trabalhadores = n_trab

    def _zerar_janela(self):
        """Contadores da amostra atual."""
        self.j = {"enviadas": 0, "aceitas": 0, "erros_http": 0, "timeouts": 0, "outros_erros": 0,
                  "descartadas": 0, "lat": [], "atraso": [], "conf": [], "nao_confirmadas": 0,
                  "codigos": {}}

    def iniciar(self):
        self.cpu0 = os.times()
        for t in self.threads:
            t.start()
        return self

    # ---- threads ----
    def _agendar(self):
        """Marca o horário de cada envio. Se a fila passar de FILA_MAX_S segundos
        de mensagens, descarta em vez de acumular sem limite."""
        intervalo = 1.0 / self.taxa
        proximo = time.time()
        seq = 0
        while not self.parar_envio.is_set():
            agora = time.time()
            if agora < proximo:
                time.sleep(min(proximo - agora, 0.05))
                continue
            if self.fila.qsize() > self.taxa * FILA_MAX_S + 50:
                with self.lock:
                    self.j["descartadas"] += 1
                    self.total["descartadas"] += 1
            else:
                self.fila.put((proximo, seq))
            seq += 1
            proximo += intervalo

    def _corpo(self, seq):
        """JSON da mensagem: payload indexation (type 2) com índice "estagio-t2"
        e tam_dados bytes de dados (completados com "x"), tudo em hexadecimal."""
        dados = json.dumps({"seq": seq, "t": round(time.time(), 3)}).encode()
        dados += b"x" * max(0, self.tam_dados - len(dados))
        return json.dumps({"payload": {"type": 2, "index": b"estagio-t2".hex(),
                                       "data": dados.hex()}}).encode()

    def _trabalhar(self):
        """Faz os POST e conta o resultado: aceita, erro HTTP, timeout ou outro erro.
        "atraso" é quanto o envio esperou na fila além do horário marcado."""
        while not self.parar_envio.is_set():
            try:
                t_prog, seq = self.fila.get(timeout=0.5)
            except queue.Empty:
                continue
            url = self.urls[seq % len(self.urls)]
            req = urllib.request.Request(url + "/messages", data=self._corpo(seq), method="POST",
                                         headers={"Content-Type": "application/json"})
            inicio = time.time()
            codigo, msg_id = None, None
            try:
                with urllib.request.urlopen(req, timeout=TIMEOUT_POST) as resp:
                    codigo = resp.status
                    msg_id = json.loads(resp.read()).get("data", {}).get("messageId")
                tipo = "ok" if codigo in (200, 201) else "erros_http"
            except urllib.error.HTTPError as e:
                codigo, tipo = e.code, "erros_http"
            except (TimeoutError, OSError) as e:
                tipo = "timeouts" if "timed out" in str(e).lower() or isinstance(e, TimeoutError) else "outros_erros"
            except Exception:
                tipo = "outros_erros"
            fim = time.time()
            with self.lock:
                self.j["enviadas"] += 1
                self.total["enviadas"] += 1
                self.j["atraso"].append((inicio - t_prog) * 1000)
                if tipo == "ok":
                    self.j["aceitas"] += 1
                    self.total["aceitas"] += 1
                    self.j["lat"].append((fim - inicio) * 1000)
                    if msg_id and seq % self.acompanhar_cada == 0:
                        self.pendentes[msg_id] = (inicio, url)
                else:
                    self.j[tipo] += 1
                    self.total["falhas"] += 1
                    if codigo:
                        self.j["codigos"][codigo] = self.j["codigos"].get(codigo, 0) + 1

    def _acompanhar(self):
        """A cada 2 s, consulta o metadata das mensagens acompanhadas. Confirmada =
        tem referencedByMilestoneIndex. Passou de limite_conf sem confirmar = falha."""
        while not self.parar_tudo.is_set():
            with self.lock:
                itens = list(self.pendentes.items())
            for msg_id, (t0, url) in itens:
                if self.parar_tudo.is_set():
                    break
                agora = time.time()
                try:
                    with urllib.request.urlopen(f"{url}/messages/{msg_id}/metadata", timeout=3) as resp:
                        meta = json.loads(resp.read()).get("data", {})
                except Exception:
                    meta = {}
                with self.lock:
                    if meta.get("referencedByMilestoneIndex") is not None:
                        self.j["conf"].append(agora - t0)
                        self.total["confirmadas"] += 1
                        self.pendentes.pop(msg_id, None)
                    elif agora - t0 > self.limite_conf:
                        self.j["nao_confirmadas"] += 1
                        self.total["nao_confirmadas"] += 1
                        self.pendentes.pop(msg_id, None)
            self.parar_tudo.wait(2)

    # ---- controle ----
    def janela(self):
        """Medidas desde a chamada anterior (uma linha do carga.csv) e zera os contadores."""
        agora = time.time()
        with self.lock:
            j, self.j = self.j, None
            self._zerar_janela()
            dt = max(agora - self.t_janela, 1e-6)
            self.t_janela = agora
            pend = len(self.pendentes)
        cpu = os.times()
        cpu_s = (cpu.user - self.cpu0.user) + (cpu.system - self.cpu0.system)
        self.cpu0 = cpu
        falhas = j["erros_http"] + j["timeouts"] + j["outros_erros"]
        return {
            "janela_s": round(dt, 1), "taxa_alvo": self.taxa,
            "enviadas": j["enviadas"], "aceitas": j["aceitas"],
            "aceitas_por_s": round(j["aceitas"] / dt, 2),
            "erros_http": j["erros_http"], "timeouts": j["timeouts"], "outros_erros": j["outros_erros"],
            "falhas_pct": round(100 * falhas / j["enviadas"], 1) if j["enviadas"] else 0.0,
            "codigos": " ".join(f"{k}:{v}" for k, v in sorted(j["codigos"].items())),
            "descartadas": j["descartadas"], "fila": self.fila.qsize(),
            "post_p50_ms": pct(j["lat"], 50), "post_p95_ms": pct(j["lat"], 95),
            "post_max_ms": round(max(j["lat"]), 1) if j["lat"] else None,
            "atraso_fila_p95_ms": pct(j["atraso"], 95),
            "confirmadas": len(j["conf"]), "conf_p50_s": pct(j["conf"], 50),
            "conf_p95_s": pct(j["conf"], 95), "nao_confirmadas": j["nao_confirmadas"],
            "conf_pendentes": pend,
            "cpu_gerador_pct": round(100 * cpu_s / dt, 1),
        }

    def parar_envios(self):
        self.parar_envio.set()

    def esperar_confirmacoes(self, limite_s):
        """Depois de parar os envios, espera as mensagens acompanhadas confirmarem."""
        fim = time.time() + limite_s
        while time.time() < fim and not base.parar_pedido:
            with self.lock:
                if not self.pendentes:
                    break
            time.sleep(1)
        with self.lock:
            # As últimas mensagens viram pontas (tips) sem ninguém para aprová-las quando a
            # carga para: não contam como falha do nó, ficam registradas à parte
            restantes = len(self.pendentes)
            self.total["pendentes_no_fim"] = restantes
            self.pendentes.clear()
        self.parar_tudo.set()
        return restantes


def avaliar_carga(c, taxa, coo_s):
    """Problemas de carga da amostra (critérios no início do arquivo)."""
    p = []
    if c["enviadas"] and c["falhas_pct"] > 100 * ERROS_MAX:
        p.append("carga_erros")
    if c["aceitas"] < VAZAO_MIN * taxa * c["janela_s"] - 2:
        p.append("carga_vazao")
    if c["descartadas"]:
        p.append("carga_fila")
    if (c["conf_p95_s"] is not None and c["conf_p95_s"] > 3 * coo_s + 10) or c["nao_confirmadas"]:
        p.append("conf_lenta")
    return p


# =====================================================================
# Saída: colunas de cada CSV (o T1 não tem taxa_alvo nem carga.csv)
# =====================================================================

CAMPOS_HOST = ["t_s", "n_nos", "taxa_alvo", "fase", "cpu_pct", "iowait_pct", "load1", "mem_total_mb",
               "mem_disponivel_mb", "mem_usada_mb", "swap_usado_mb", "containers_externos", "problemas"]
CAMPOS_CT = ["t_s", "n_nos", "taxa_alvo", "container", "papel", "cpu_pct", "mem_mb", "rede_rx_mb", "rede_tx_mb"]
CAMPOS_NOS = ["t_s", "n_nos", "taxa_alvo", "no", "api_ok", "latencia_ms", "saudavel", "latest_ms",
              "confirmed_ms", "msgs_por_s", "ref_msgs_por_s", "peers_conectados", "erro"]
CAMPOS_CARGA = ["t_s", "n_nos", "taxa_alvo", "fase", "janela_s", "enviadas", "aceitas", "aceitas_por_s",
                "erros_http", "timeouts", "outros_erros", "falhas_pct", "codigos", "descartadas", "fila",
                "post_p50_ms", "post_p95_ms", "post_max_ms", "atraso_fila_p95_ms", "confirmadas",
                "conf_p50_s", "conf_p95_s", "nao_confirmadas", "conf_pendentes", "cpu_gerador_pct",
                "ref_msgs_por_s_rede"]
CAMPOS_PAT = ["n_nos", "taxa_alvo", "veredito", "motivo", "amostras", "pct_sinc_carga", "pct_hardware",
              *base.PROBLEMAS_SINC, *PROBLEMAS_CARGA, *base.PROBLEMAS_HW,
              "enviadas", "aceitas", "aceitas_por_s_media", "falhas_pct", "descartadas",
              "post_p50_ms", "post_p95_ms", "conf_p50_s", "conf_p95_s", "confirmadas_acompanhadas",
              "nao_confirmadas", "pendentes_no_fim", "ref_msgs_por_s_rede", "cpu_host_media", "cpu_host_max", "load1_max",
              "mem_usada_media_mb", "mem_tangle_media_mb", "cpu_tangle_media_pct", "cpu_gerador_media_pct",
              "latencia_info_mediana_ms", "swap_max_mb", "containers_externos_max", "subida_s",
              "inicio", "fim"]


def abrir_saida(pasta):
    """Mesma classe Saida do T1, mas com as colunas deste teste."""
    s = base.Saida.__new__(base.Saida)
    s.pasta, s._arquivos, s._escritores = pasta, {}, {}
    for nome, campos in (("host", CAMPOS_HOST), ("containers", CAMPOS_CT), ("nos", CAMPOS_NOS),
                         ("carga", CAMPOS_CARGA), ("patamares", CAMPOS_PAT)):
        caminho = os.path.join(pasta, f"{nome}.csv")
        novo = not os.path.exists(caminho)
        f = open(caminho, "a", newline="")
        w = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore")
        if novo:
            w.writeheader()
        s._arquivos[nome], s._escritores[nome] = f, w
    return s


# =====================================================================
# Patamar (N fixo, uma taxa)
# =====================================================================

def patamar_taxa(n, taxa, ips, args, saida, hostmon, linha_base, t0_teste, subida_s):
    """Uma taxa com a Tangle já no ar: liga o gerador, mede, julga.
    Devolve a linha do patamares.csv."""
    coo_s = base.segundos(args.coo_intervalo)
    log(f"--- N={n} | taxa {taxa} msg/s por {args.duracao_min} min ---")
    resumo = {"n_nos": n, "taxa_alvo": taxa, "subida_s": subida_s,
              "inicio": datetime.now().isoformat(timespec="seconds")}
    ger = Gerador(list(ips.values()), taxa, args.tam_dados, coo_s).iniciar()
    t_ini = time.time()
    fim_monit = t_ini + args.duracao_min * 60
    fim_aquec = t_ini + args.aquecimento_min * 60
    ctx = {"max_conf": -1, "t_max_conf": time.time()}
    avaliadas, cont = [], {k: 0 for k in SINC_OU_CARGA + base.PROBLEMAS_HW}
    critico = False
    base.dormir(min(args.amostra_s, 5))
    ger.janela()   # descarta a primeira janela (gerador acabou de começar)

    # Laço de amostras: igual ao do T1, mais as medidas do gerador
    with ThreadPoolExecutor(max_workers=min(32, max(1, n))) as ex:
        while not base.parar_pedido and time.time() < fim_monit:
            t_amostra = time.time()
            t_s = round(t_amostra - t0_teste)
            host = hostmon.amostra()
            host["containers_externos"] = base.contar_externos()
            cts = base.stats_containers()
            nos = list(ex.map(base.consultar_no, ips.items()))
            carga = ger.janela()
            # Mensagens confirmadas por segundo na rede (mediana entre os nós)
            ref = [r.get("ref_msgs_por_s") for r in nos if r.get("ref_msgs_por_s") is not None]
            carga["ref_msgs_por_s_rede"] = round(statistics.median(ref), 1) if ref else None

            problemas = base.avaliar(n, host, nos, ctx, linha_base["swap_usado_mb"], coo_s, args.amostra_s)
            problemas += avaliar_carga(carga, taxa, coo_s)
            fase = "aquecimento" if t_amostra < fim_aquec else "avaliacao"
            if fase == "avaliacao":
                for p in problemas:
                    cont[p] += 1
                avaliadas.append({"host": host, "cts": cts, "nos": nos, "carga": carga, "problemas": problemas})

            comum = {"t_s": t_s, "n_nos": n, "taxa_alvo": taxa}
            saida.gravar("host", {**host, **comum, "fase": fase, "problemas": " ".join(problemas)})
            saida.gravar("containers", [{**c, **comum, "papel": "coo" if c["container"].endswith("-coo") else "no"}
                                        for c in cts])
            saida.gravar("nos", [{**r, **comum} for r in nos])
            saida.gravar("carga", {**carga, **comum, "fase": fase})

            log(f"  N={n} {taxa}/s t={round(t_amostra - t_ini)}s | aceitas {carga['aceitas_por_s']}/s "
                f"falhas {carga['falhas_pct']}% | POST p95 {carga['post_p95_ms']} ms | "
                f"conf p95 {carga['conf_p95_s']} s | CPU {host['cpu_pct']}% | "
                f"mem disp {host['mem_disponivel_mb']} MB"
                + (f" | PROBLEMAS: {' '.join(problemas)}" if problemas else ""))

            if host["mem_disponivel_mb"] < base.MEM_CRITICA * host["mem_total_mb"]:
                log("  [!] Memória crítica (< 5 %): encerrando a taxa para proteger a máquina")
                critico = True
                break
            base.dormir(args.amostra_s - (time.time() - t_amostra))

    # Para a carga e espera as últimas mensagens acompanhadas confirmarem
    ger.parar_envios()
    sem_conf = ger.esperar_confirmacoes(3 * coo_s + 10)
    tot = ger.total

    # Veredito: problemas de sincronia e de carga pesam igual
    na = len(avaliadas)
    n_sc = sum(1 for a in avaliadas if any(p in SINC_OU_CARGA for p in a["problemas"]))
    n_hw = sum(1 for a in avaliadas if any(p in base.PROBLEMAS_HW for p in a["problemas"]))
    pct_sc = round(100 * n_sc / na, 1) if na else None
    pct_hw = round(100 * n_hw / na, 1) if na else None
    cg = [a["carga"] for a in avaliadas]

    if base.parar_pedido:
        veredito, motivo = "interrompido", "teste parado pelo usuário"
    elif critico:
        veredito, motivo = "saturado", "memória crítica"
    elif not na:
        veredito, motivo = "saturado", "nenhuma amostra depois do aquecimento"
    elif pct_sc >= base.PCT_SATURADO:
        principais = sorted(((cont[k], k) for k in SINC_OU_CARGA if cont[k]), reverse=True)[:3]
        veredito = "saturado"
        motivo = f"{pct_sc}% das amostras com problema: " + ", ".join(f"{k} ({v})" for v, k in principais)
    elif n_sc or pct_hw >= base.PCT_SATURADO:
        veredito, motivo = "instavel", f"{pct_sc}% sincronia/carga, {pct_hw}% hardware"
    else:
        veredito, motivo = "estavel", ""

    resumo.update({
        "veredito": veredito, "motivo": motivo, "amostras": na,
        "pct_sinc_carga": pct_sc, "pct_hardware": pct_hw, **cont,
        "enviadas": tot["enviadas"], "aceitas": tot["aceitas"],
        "aceitas_por_s_media": base.media([c["aceitas_por_s"] for c in cg]),
        "falhas_pct": round(100 * tot["falhas"] / tot["enviadas"], 2) if tot["enviadas"] else None,
        "descartadas": tot["descartadas"],
        "post_p50_ms": base.media([c["post_p50_ms"] for c in cg]),
        "post_p95_ms": base.media([c["post_p95_ms"] for c in cg]),
        "conf_p50_s": base.media([c["conf_p50_s"] for c in cg]),
        "conf_p95_s": base.media([c["conf_p95_s"] for c in cg]),
        "confirmadas_acompanhadas": tot["confirmadas"], "nao_confirmadas": tot["nao_confirmadas"],
        "pendentes_no_fim": tot["pendentes_no_fim"],
        "ref_msgs_por_s_rede": base.media([c["ref_msgs_por_s_rede"] for c in cg]),
        "cpu_host_media": base.media([a["host"]["cpu_pct"] for a in avaliadas]),
        "cpu_host_max": max((a["host"]["cpu_pct"] for a in avaliadas), default=None),
        "load1_max": max((a["host"]["load1"] for a in avaliadas), default=None),
        "mem_usada_media_mb": base.media([a["host"]["mem_usada_mb"] for a in avaliadas]),
        "mem_tangle_media_mb": base.media([sum(c["mem_mb"] or 0 for c in a["cts"]) for a in avaliadas]),
        "cpu_tangle_media_pct": base.media([sum(c["cpu_pct"] or 0 for c in a["cts"]) for a in avaliadas]),
        "cpu_gerador_media_pct": base.media([c["cpu_gerador_pct"] for c in cg]),
        "latencia_info_mediana_ms": statistics.median(
            [r["latencia_ms"] for a in avaliadas for r in a["nos"] if r.get("latencia_ms") is not None] or [0]),
        "swap_max_mb": max((a["host"]["swap_usado_mb"] for a in avaliadas), default=None),
        "containers_externos_max": max((a["host"]["containers_externos"] for a in avaliadas), default=None),
        "fim": datetime.now().isoformat(timespec="seconds"),
    })
    log(f"  N={n} {taxa}/s: {veredito.upper()} {('(' + motivo + ')') if motivo else ''} | "
        f"aceitas {resumo['aceitas_por_s_media']}/s | POST p95 {resumo['post_p95_ms']} ms | "
        f"conf p50 {resumo['conf_p50_s']} s | não confirmadas {tot['nao_confirmadas']} "
        f"(+{sem_conf} pendentes ao parar a carga)")
    return resumo


# =====================================================================
# Principal
# =====================================================================

def main():
    ap = argparse.ArgumentParser(description="T2/T3: carga progressiva (roda na máquina do laboratório).")
    ap.add_argument("--nos", type=int, nargs="+", default=[8])
    ap.add_argument("--taxas", type=float, nargs="+", default=[1, 2, 5, 10, 20, 50, 100, 200])
    ap.add_argument("--duracao-min", type=float, default=5)
    ap.add_argument("--aquecimento-min", type=float, default=1)
    ap.add_argument("--amostra-s", type=float, default=15)
    ap.add_argument("--coo-intervalo", default="10s")
    ap.add_argument("--tam-dados", type=int, default=256, help="bytes de dados por mensagem (padrão 256)")
    ap.add_argument("--parar-apos", type=int, default=1, help="passa ao próximo N depois de X taxas saturadas seguidas")
    ap.add_argument("--pausa-s", type=float, default=30)
    ap.add_argument("--nome", default=datetime.now().strftime("%Y%m%d_%H%M%S"))
    args = ap.parse_args()

    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, base.ao_sinal)

    pasta = os.path.join(DIR, "resultados", f"t2_{args.nome}")
    os.makedirs(pasta, exist_ok=True)
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))

    meta = {"teste": "T2/T3 - carga progressiva", "nome": args.nome, "parametros": vars(args),
            "criterios": {"erros_max": ERROS_MAX, "vazao_min": VAZAO_MIN, "fila_max_s": FILA_MAX_S,
                          "limite_milestones": base.LIMITE_MS, "cpu_alta_pct": base.CPU_ALTA,
                          "mem_baixa_frac": base.MEM_BAIXA, "mem_critica_frac": base.MEM_CRITICA,
                          "swap_crescimento_mb": base.SWAP_CRESC_MB, "pct_saturado": base.PCT_SATURADO},
            "maquina": base.info_maquina(), "inicio": datetime.now().isoformat(timespec="seconds"),
            "patamares": [], "estado": "rodando"}
    base.salvar_meta(pasta, meta)
    log(f"T2 iniciado em {meta['maquina']['hostname']} | N = {args.nos} | taxas = {args.taxas} | {pasta}")

    saida = abrir_saida(pasta)
    try:
        base.liberar_rota_peers()
        base.derrubar_tangle(args)

        # Linha de base: a máquina antes de subir qualquer Tangle
        hostmon = base.Host()
        time.sleep(2)
        amostras = []
        for _ in range(5):
            amostras.append(hostmon.amostra())
            time.sleep(2)
        linha_base = {k: round(statistics.mean(a[k] for a in amostras), 1) for k in amostras[0]}
        linha_base["containers_externos"] = base.contar_externos()
        meta["linha_base"] = linha_base
        base.salvar_meta(pasta, meta)
        log(f"Linha de base: CPU {linha_base['cpu_pct']}% | mem usada {linha_base['mem_usada_mb']} MB | "
            f"swap {linha_base['swap_usado_mb']} MB")

        # Para cada N: sobe a Tangle uma vez e passa por todas as taxas
        t0 = time.time()
        for n in args.nos:
            if base.parar_pedido:
                break
            log(f"=== N={n}: subindo {n} nó(s) + coordenador ===")
            ok, subida_s = base.subir_tangle(n, args, pasta)
            ips = base.ips_nos() if ok else {}
            if not ok or not ips:
                log(f"  Subida falhou em {subida_s} s (veja subida_N{n}.log)")
                r = {"n_nos": n, "veredito": "saturado" if not base.parar_pedido else "interrompido",
                     "motivo": "tangle não subiu", "subida_s": subida_s}
                saida.gravar("patamares", r)
                meta["patamares"].append(r)
                base.derrubar_tangle(args)
                continue
            log(f"  Tangle no ar em {subida_s} s ({len(ips)} nós). Esperando 30 s antes da carga...")
            base.dormir(30)

            saturados = 0
            for i, taxa in enumerate(args.taxas):
                if base.parar_pedido:
                    break
                resumo = patamar_taxa(n, taxa, ips, args, saida, hostmon, linha_base, t0, subida_s)
                saida.gravar("patamares", resumo)
                meta["patamares"].append(resumo)
                base.salvar_meta(pasta, meta)
                saturados = saturados + 1 if resumo["veredito"] == "saturado" else 0
                if saturados >= args.parar_apos:
                    log(f"  N={n}: {saturados} taxa(s) saturada(s) seguida(s); próximo N.")
                    break
                if i < len(args.taxas) - 1:
                    base.dormir(args.pausa_s)
            base.derrubar_tangle(args)
            base.dormir(args.pausa_s)
        meta["estado"] = "interrompido" if base.parar_pedido else "concluido"
    except Exception as e:
        meta["estado"] = f"erro: {type(e).__name__}: {e}"
        log(f"ERRO: {type(e).__name__}: {e}")
        raise
    finally:
        # Sempre derruba a Tangle e salva o meta.json, mesmo com erro
        base.derrubar_tangle(args)
        meta["fim"] = datetime.now().isoformat(timespec="seconds")
        maior = {}
        for p in meta["patamares"]:
            if p.get("veredito") == "estavel":
                maior[p["n_nos"]] = max(maior.get(p["n_nos"], 0), p["taxa_alvo"])
        meta["maior_taxa_estavel_por_n"] = maior
        base.salvar_meta(pasta, meta)
        if os.path.exists(PIDFILE):
            os.remove(PIDFILE)
        log(f"T2 {meta['estado']}. Maior taxa estável por N: {maior}. Resultados: {pasta}")


if __name__ == "__main__":
    main()
