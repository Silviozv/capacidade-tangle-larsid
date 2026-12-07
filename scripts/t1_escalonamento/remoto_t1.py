#!/usr/bin/env python3
"""
T1 - Escalonamento de nós numa máquina, sem carga.

Mede quantos nós Hornet uma máquina suporta ao mesmo tempo.

Executado na máquina do laboratório, em segundo plano. É enviado e iniciado
pelo teste_escalonamento.py, a partir da máquina local.

Para cada quantidade de nós N (1, 2, 4, 8...), um "patamar":
  1. sobe uma Tangle nova com N nós + coordenador (subir_tangle.sh)
  2. a cada 15 s, durante 10 min, mede:
       - a máquina: CPU, memória disponível, swap, load
       - os containers: CPU, memória e rede (docker stats)
       - cada nó: /api/v1/info (isHealthy, milestones) e /api/v1/peers
  3. marca em cada amostra os problemas encontrados (lista abaixo)
  4. derruba a Tangle e dá o veredito: estavel, instavel ou saturado
O teste termina no primeiro patamar saturado.

Os 2 primeiros minutos de cada patamar são aquecimento: são gravados, mas não
entram no veredito (os nós ainda estão se conectando).

Problemas de sincronia:
  api_falhou    algum nó não respondeu /api/v1/info
  nao_saudavel  algum nó com isHealthy = false
  dessinc       nós com milestone confirmado diferente (mais de 2 de diferença),
                ou algum nó com latest - confirmed > 2
  peers         algum nó com menos peers conectados do que N
  ms_parado     nenhum milestone novo em 3 intervalos do coordenador

Alertas de hardware:
  cpu           CPU da máquina >= 95 %
  memoria       memória disponível < 10 % do total
  swap          swap em uso cresceu mais de 256 MB desde o início
  latencia      mediana do tempo de resposta da API > 1000 ms

Veredito do patamar:
  saturado  Tangle não subiu, memória abaixo de 5 % (o patamar é encerrado
            na hora), ou >= 25 % das amostras com problema de sincronia
  instavel  alguma amostra com problema de sincronia, ou >= 25 % com alerta de hardware
  estavel   nenhum dos anteriores

Saída em resultados/t1_<nome>/:
  meta.json        parâmetros, critérios, máquina e resumo de cada patamar
  patamares.csv    uma linha por N (a tabela principal)
  host.csv         amostras da máquina
  containers.csv   amostras do docker stats
  nos.csv          amostras da API de cada nó
  subida_N<n>.log  saída do subir_tangle.sh em cada patamar
"""

import argparse
import csv
import json
import os
import re
import signal
import statistics
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPT_TANGLE = os.path.join(DIR, "subir_tangle.sh")
PIDFILE = os.path.join(DIR, "t1.pid")    # o controle_remoto.py usa para achar o processo

# Nomes da Tangle deste teste (containers t1-node0..., rede t1-net)
PREFIXO = "t1"
REDE = "t1-net"
ROTULO = f"tcc.tangle={PREFIXO}"

# Limites dos critérios (explicados no início do arquivo)
LIMITE_MS = 2                 # milestones de diferença tolerados
CPU_ALTA = 95.0               # %
MEM_BAIXA = 0.10              # fração do total
MEM_CRITICA = 0.05            # fração do total: encerra o patamar na hora
SWAP_CRESC_MB = 256
LATENCIA_ALTA_MS = 1000
PCT_SATURADO = 25.0           # % de amostras

PROBLEMAS_SINC = ["api_falhou", "nao_saudavel", "dessinc", "peers", "ms_parado"]
PROBLEMAS_HW = ["cpu", "memoria", "swap", "latencia"]

# Vira True quando chega um sinal de parada (ex.: comando "parar")
parar_pedido = False


def ao_sinal(sig, _frame):
    """Apenas marca o pedido de parada. O laço principal termina a etapa atual,
    derruba a Tangle e salva os resultados."""
    global parar_pedido
    parar_pedido = True
    log(f"Sinal {sig} recebido: encerrando depois da etapa atual...")


def log(msg):
    print(f"[{datetime.now():%d/%m %H:%M:%S}] {msg}", flush=True)


def dormir(segundos):
    """sleep interrompido assim que há pedido de parada."""
    fim = time.time() + segundos
    while not parar_pedido and time.time() < fim:
        time.sleep(min(1.0, fim - time.time()))


def sh(cmd, timeout=120):
    """Roda um comando de shell e devolve o resultado (saída em texto)."""
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)


# =====================================================================
# Máquina: CPU, memória e swap lidos direto do /proc
# =====================================================================

class Host:
    """Mede a máquina. A CPU é calculada pela diferença entre duas leituras
    do /proc/stat (contadores acumulados desde o boot), por isso a classe
    guarda a leitura anterior."""

    def __init__(self):
        self.anterior = self._ler_cpu()

    @staticmethod
    def _ler_cpu():
        """Primeira linha do /proc/stat: tempo da CPU em cada estado."""
        with open("/proc/stat") as f:
            v = [int(x) for x in f.readline().split()[1:]]
        total = sum(v[:8])                # user nice system idle iowait irq softirq steal
        return total, v[3] + v[4], v[4]   # total, ocioso (idle+iowait), iowait

    @staticmethod
    def memoria():
        """Memória em MB. "Disponível" é o MemAvailable: o que dá para usar
        sem swap, já contando o cache que o Linux pode liberar."""
        m = {}
        with open("/proc/meminfo") as f:
            for linha in f:
                chave, valor = linha.split(":", 1)
                m[chave] = int(valor.split()[0]) // 1024  # MiB
        return {
            "mem_total_mb": m["MemTotal"],
            "mem_disponivel_mb": m["MemAvailable"],
            "mem_usada_mb": m["MemTotal"] - m["MemAvailable"],
            "swap_usado_mb": m["SwapTotal"] - m["SwapFree"],
        }

    def amostra(self):
        """CPU média desde a amostra anterior, load e memória."""
        total, ocioso, iowait = self._ler_cpu()
        t0, o0, w0 = self.anterior
        self.anterior = (total, ocioso, iowait)
        dt = max(total - t0, 1)
        with open("/proc/loadavg") as f:
            load1 = float(f.read().split()[0])
        r = {
            "cpu_pct": round(100 * (1 - (ocioso - o0) / dt), 1),
            "iowait_pct": round(100 * (iowait - w0) / dt, 1),
            "load1": load1,
        }
        r.update(self.memoria())
        return r


def info_maquina():
    """Dados fixos da máquina, guardados no meta.json."""
    def saida(cmd):
        try:
            return sh(cmd, 30).stdout.strip()
        except Exception:
            return ""
    return {
        "hostname": saida("hostname"),
        "cpu_modelo": saida("LC_ALL=C lscpu | sed -n 's/^Model name:[[:space:]]*//p' | head -1"),
        "threads": os.cpu_count(),
        "mem_total_mb": Host.memoria()["mem_total_mb"],
        "kernel": saida("uname -r"),
        "docker_versao": saida("docker version -f '{{.Server.Version}}'"),
        "python": sys.version.split()[0],
    }


# =====================================================================
# Docker e Tangle
# =====================================================================

# Fator para converter cada unidade do docker stats em MB
_UNIDADES = {"b": 1e-6, "kb": 1e-3, "kib": 1024 / 1e6, "mb": 1.0, "mib": 1.048576,
             "gb": 1e3, "gib": 1073.741824, "tb": 1e6, "tib": 1099511.627776}


def para_mb(texto):
    """Converte textos como "44.5MiB" ou "1.2kB" em MB."""
    m = re.match(r"\s*([\d.]+)\s*([a-zA-Z]+)", texto or "")
    if not m:
        return None
    return round(float(m.group(1)) * _UNIDADES.get(m.group(2).lower(), 0), 2)


def ids_tangle():
    """IDs dos containers desta Tangle (pelo rótulo)."""
    return sh(f"docker ps -q --filter label={ROTULO}").stdout.split()


def contar_externos():
    """Containers que não são desta Tangle (de outras pessoas, por exemplo)."""
    todos = set(sh("docker ps -q").stdout.split())
    return len(todos - set(ids_tangle()))


def stats_containers():
    """CPU, memória e rede de cada container da Tangle (uma leitura do docker stats)."""
    ids = ids_tangle()
    if not ids:
        return []
    proc = sh("docker stats --no-stream --format '{{json .}}' " + " ".join(ids), 90)
    linhas = []
    for linha in proc.stdout.splitlines():
        try:
            d = json.loads(linha)
        except json.JSONDecodeError:
            continue
        rede = (d.get("NetIO") or "").split("/")
        linhas.append({
            "container": d.get("Name", ""),
            "cpu_pct": float((d.get("CPUPerc") or "0").rstrip("%") or 0),
            "mem_mb": para_mb((d.get("MemUsage") or "").split("/")[0]),
            "rede_rx_mb": para_mb(rede[0]) if rede else None,
            "rede_tx_mb": para_mb(rede[1]) if len(rede) > 1 else None,
        })
    return linhas


def ips_nos():
    """{nome: ip} dos nós (sem o coordenador)."""
    ids = ids_tangle()
    if not ids:
        return {}
    fmt = '{{.Name}} {{(index .NetworkSettings.Networks "%s").IPAddress}}' % REDE
    proc = sh(f"docker inspect -f '{fmt}' " + " ".join(ids))
    ips = {}
    for linha in proc.stdout.splitlines():
        partes = linha.strip().lstrip("/").split()
        if len(partes) == 2 and partes[0].startswith(f"{PREFIXO}-node"):
            ips[partes[0]] = partes[1]
    return dict(sorted(ips.items(), key=lambda kv: int(re.sub(r"\D", "", kv[0]) or 0)))


def http_json(url, timeout=5):
    """GET na API do nó. Devolve (dados, tempo de resposta em ms)."""
    inicio = time.time()
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        dados = json.loads(resp.read().decode())
    return dados.get("data", dados), round((time.time() - inicio) * 1000)


def consultar_no(item):
    """Estado de um nó: saudável, milestones, latência e peers conectados.
    Se o nó não responder, a falha vira dado (api_ok = 0), sem parar o teste."""
    nome, ip = item
    r = {"no": nome, "api_ok": 0}
    try:
        info, lat = http_json(f"http://{ip}:14265/api/v1/info")
        r.update({
            "api_ok": 1, "latencia_ms": lat,
            "saudavel": int(bool(info.get("isHealthy"))),
            "latest_ms": info.get("latestMilestoneIndex"),
            "confirmed_ms": info.get("confirmedMilestoneIndex"),
            "msgs_por_s": info.get("messagesPerSecond"),
            "ref_msgs_por_s": info.get("referencedMessagesPerSecond"),
        })
    except Exception as e:
        r["erro"] = type(e).__name__
        return r
    try:
        peers, _ = http_json(f"http://{ip}:14265/api/v1/peers")
        r["peers_conectados"] = sum(1 for p in peers if p.get("connected"))
    except Exception:
        r["peers_conectados"] = None
    return r


def liberar_rota_peers():
    """Torna /api/v1/peers público na cópia local dos modelos de configuração
    (por padrão só responde para 127.0.0.1, e o monitor consulta pela rede do Docker)."""
    for nome in ("config-node.json", "config-coo.json"):
        caminho = os.path.join(DIR, "hornet_config", nome)
        with open(caminho, encoding="utf-8") as f:
            cfg = json.load(f)
        rotas = cfg.setdefault("restAPI", {}).setdefault("publicRoutes", [])
        if "/api/v1/peers*" not in rotas:
            rotas.append("/api/v1/peers*")
            with open(caminho, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)


def env_tangle(args):
    """Variáveis de ambiente para o subir_tangle.sh (sem publicar portas no host)."""
    return dict(os.environ, REDE=REDE, PREFIXO=PREFIXO, COO_INTERVALO=args.coo_intervalo,
                PUBLICAR_PORTAS="0")


def derrubar_tangle(args):
    """Remove os containers desta Tangle (subir_tangle.sh parar)."""
    try:
        subprocess.run(["bash", SCRIPT_TANGLE, "parar"], env=env_tangle(args),
                       capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        log("  [!] 'parar' demorou mais de 5 min")


def subir_tangle(n, args, pasta):
    """Roda o subir_tangle.sh N, com tempo limite. Retorna (ok, segundos)."""
    inicio = time.time()
    caminho_log = os.path.join(pasta, f"subida_N{n}.log")
    with open(caminho_log, "w") as saida:
        proc = subprocess.Popen(["bash", SCRIPT_TANGLE, str(n)], env=env_tangle(args),
                                stdout=saida, stderr=subprocess.STDOUT, start_new_session=True)
        limite = 300 + 15 * n
        while proc.poll() is None:
            if parar_pedido or time.time() - inicio > limite:
                proc.terminate()
                try:
                    proc.wait(30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                motivo = "interrompida" if parar_pedido else f"passou de {limite} s"
                saida.write(f"\n[T1] subida {motivo}\n")
                return False, round(time.time() - inicio)
            time.sleep(1)
    return proc.returncode == 0, round(time.time() - inicio)


# =====================================================================
# Saída: colunas de cada CSV e gravação
# =====================================================================

CAMPOS_HOST = ["t_s", "n_nos", "fase", "cpu_pct", "iowait_pct", "load1", "mem_total_mb",
               "mem_disponivel_mb", "mem_usada_mb", "swap_usado_mb", "containers_externos",
               "problemas"]
CAMPOS_CT = ["t_s", "n_nos", "container", "papel", "cpu_pct", "mem_mb", "rede_rx_mb", "rede_tx_mb"]
CAMPOS_NOS = ["t_s", "n_nos", "no", "api_ok", "latencia_ms", "saudavel", "latest_ms",
              "confirmed_ms", "msgs_por_s", "ref_msgs_por_s", "peers_conectados", "erro"]
CAMPOS_PAT = ["n_nos", "veredito", "motivo", "subida_ok", "subida_s", "t_todos_sincronizados_s",
              "amostras", "pct_sincronia", "pct_hardware", *PROBLEMAS_SINC, *PROBLEMAS_HW,
              "cpu_host_media", "cpu_host_max", "load1_max", "mem_usada_media_mb",
              "mem_tangle_media_mb", "mem_por_no_mb", "cpu_tangle_media_pct", "cpu_por_no_pct",
              "latencia_mediana_ms", "swap_max_mb", "containers_externos_max", "inicio", "fim"]


class Saida:
    """CSVs abertos em modo de acréscimo. Cada linha é gravada na hora (flush):
    se o teste for interrompido, o que já foi medido não se perde."""

    def __init__(self, pasta):
        self.pasta = pasta
        self._arquivos = {}
        self._escritores = {}
        for nome, campos in (("host", CAMPOS_HOST), ("containers", CAMPOS_CT),
                             ("nos", CAMPOS_NOS), ("patamares", CAMPOS_PAT)):
            caminho = os.path.join(pasta, f"{nome}.csv")
            novo = not os.path.exists(caminho)
            f = open(caminho, "a", newline="")
            w = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore")
            if novo:
                w.writeheader()
            self._arquivos[nome], self._escritores[nome] = f, w

    def gravar(self, nome, linhas):
        if isinstance(linhas, dict):
            linhas = [linhas]
        self._escritores[nome].writerows(linhas)
        self._arquivos[nome].flush()


def salvar_meta(pasta, meta):
    """Grava num arquivo temporário e troca de uma vez (os.replace), para
    quem estiver lendo nunca ver um meta.json pela metade."""
    tmp = os.path.join(pasta, "meta.json.tmp")
    with open(tmp, "w") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    os.replace(tmp, os.path.join(pasta, "meta.json"))


# =====================================================================
# Patamar: sobe a Tangle, mede, julga e derruba
# =====================================================================

def segundos(texto):
    """Converte "10s", "1m", "500ms" em segundos."""
    m = re.fullmatch(r"(\d+)(ms|s|m|h)?", texto.strip())
    if not m:
        return 60
    valor, unidade = int(m.group(1)), m.group(2) or "s"
    return valor * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unidade]


def avaliar(n, host, nos, ctx, base_swap, coo_s, amostra_s):
    """Lista de problemas da amostra (critérios no início do arquivo).
    ctx guarda o maior milestone já visto e quando ele apareceu (para o ms_parado)."""
    p = []
    if any(not r["api_ok"] for r in nos) or len(nos) < n:
        p.append("api_falhou")
    ok = [r for r in nos if r["api_ok"]]
    if any(not r.get("saudavel") for r in ok):
        p.append("nao_saudavel")
    conf = [r["confirmed_ms"] for r in ok if r.get("confirmed_ms") is not None]
    atraso = [r["latest_ms"] - r["confirmed_ms"] for r in ok
              if r.get("latest_ms") is not None and r.get("confirmed_ms") is not None]
    if (conf and max(conf) - min(conf) > LIMITE_MS) or (atraso and max(atraso) > LIMITE_MS):
        p.append("dessinc")
    if any(r.get("peers_conectados") is not None and r["peers_conectados"] < n for r in ok):
        p.append("peers")
    if conf:
        if max(conf) > ctx["max_conf"]:
            ctx["max_conf"], ctx["t_max_conf"] = max(conf), time.time()
    if time.time() - ctx["t_max_conf"] > 3 * coo_s + amostra_s:
        p.append("ms_parado")

    if host["cpu_pct"] >= CPU_ALTA:
        p.append("cpu")
    if host["mem_disponivel_mb"] < MEM_BAIXA * host["mem_total_mb"]:
        p.append("memoria")
    if host["swap_usado_mb"] - base_swap > SWAP_CRESC_MB:
        p.append("swap")
    lat = [r["latencia_ms"] for r in ok]
    if lat and statistics.median(lat) > LATENCIA_ALTA_MS:
        p.append("latencia")
    return p


def media(v):
    """Média ignorando valores vazios."""
    v = [x for x in v if x is not None]
    return round(statistics.mean(v), 1) if v else None


def patamar(n, args, saida, hostmon, base, t0_teste):
    """Um patamar completo para N nós. Devolve a linha do patamares.csv."""
    log(f"=== Patamar N={n}: subindo {n} nó(s) + coordenador ===")
    inicio = datetime.now().isoformat(timespec="seconds")
    t_ini = time.time()
    resumo = {"n_nos": n, "inicio": inicio}

    ok_subida, subida_s = subir_tangle(n, args, saida.pasta)
    resumo.update({"subida_ok": int(ok_subida), "subida_s": subida_s})
    if not ok_subida:
        log(f"  Subida falhou em {subida_s} s (veja subida_N{n}.log)")
        derrubar_tangle(args)
        resumo.update({"veredito": "saturado" if not parar_pedido else "interrompido",
                       "motivo": "tangle não subiu", "fim": datetime.now().isoformat(timespec="seconds")})
        return resumo
    log(f"  Tangle no ar em {subida_s} s. Monitorando por {args.duracao_min} min...")

    ips = ips_nos()
    if len(ips) != n:
        log(f"  [!] esperava {n} nós, encontrei {len(ips)}")

    coo_s = segundos(args.coo_intervalo)
    ctx = {"max_conf": -1, "t_max_conf": time.time()}
    fim_monit = time.time() + args.duracao_min * 60
    fim_aquec = time.time() + args.aquecimento_min * 60
    avaliadas, cont = [], {k: 0 for k in PROBLEMAS_SINC + PROBLEMAS_HW}
    t_sinc = None
    critico = False

    # Laço de amostras: mede, julga e grava a cada args.amostra_s segundos.
    # Os nós são consultados em paralelo (até 32 ao mesmo tempo).
    with ThreadPoolExecutor(max_workers=min(32, max(1, n))) as ex:
        while not parar_pedido and time.time() < fim_monit:
            t_amostra = time.time()
            t_s = round(t_amostra - t0_teste)
            host = hostmon.amostra()
            host["containers_externos"] = contar_externos()
            cts = stats_containers()
            nos = list(ex.map(consultar_no, ips.items()))

            problemas = avaliar(n, host, nos, ctx, base["swap_usado_mb"], coo_s, args.amostra_s)
            sinc = [p for p in problemas if p in PROBLEMAS_SINC]
            if t_sinc is None and not sinc:
                t_sinc = round(time.time() - t_ini)

            fase = "aquecimento" if t_amostra < fim_aquec else "avaliacao"
            if fase == "avaliacao":
                for p in problemas:
                    cont[p] += 1
                avaliadas.append({"host": host, "cts": cts, "nos": nos, "problemas": problemas})

            saida.gravar("host", {**host, "t_s": t_s, "n_nos": n, "fase": fase,
                                  "problemas": " ".join(problemas)})
            saida.gravar("containers", [{**c, "t_s": t_s, "n_nos": n,
                                         "papel": "coo" if c["container"].endswith("-coo") else "no"}
                                        for c in cts])
            saida.gravar("nos", [{**r, "t_s": t_s, "n_nos": n} for r in nos])

            conf = [r.get("confirmed_ms") for r in nos if r.get("confirmed_ms") is not None]
            log(f"  N={n} t={round(t_amostra - t_ini)}s CPU {host['cpu_pct']}% | "
                f"mem disp {host['mem_disponivel_mb']} MB | load {host['load1']} | "
                f"API ok {sum(r['api_ok'] for r in nos)}/{n} | "
                f"confirmado {min(conf) if conf else '-'}..{max(conf) if conf else '-'}"
                + (f" | PROBLEMAS: {' '.join(problemas)}" if problemas else ""))

            if host["mem_disponivel_mb"] < MEM_CRITICA * host["mem_total_mb"]:
                log("  [!] Memória crítica (< 5 %): encerrando o patamar para proteger a máquina")
                critico = True
                break
            dormir(args.amostra_s - (time.time() - t_amostra))

    derrubar_tangle(args)

    # Veredito: conta as amostras da fase de avaliação com cada tipo de problema
    na = len(avaliadas)
    n_sinc = sum(1 for a in avaliadas if any(p in PROBLEMAS_SINC for p in a["problemas"]))
    n_hw = sum(1 for a in avaliadas if any(p in PROBLEMAS_HW for p in a["problemas"]))
    pct_sinc = round(100 * n_sinc / na, 1) if na else None
    pct_hw = round(100 * n_hw / na, 1) if na else None
    mem_tangle = [sum(c["mem_mb"] or 0 for c in a["cts"]) for a in avaliadas]
    cpu_tangle = [sum(c["cpu_pct"] or 0 for c in a["cts"]) for a in avaliadas]
    lat = [r["latencia_ms"] for a in avaliadas for r in a["nos"] if r.get("latencia_ms") is not None]

    if parar_pedido:
        veredito, motivo = "interrompido", "teste parado pelo usuário"
    elif critico:
        veredito, motivo = "saturado", "memória crítica"
    elif not na:
        veredito, motivo = "saturado", "nenhuma amostra depois do aquecimento"
    elif pct_sinc >= PCT_SATURADO:
        veredito, motivo = "saturado", f"{pct_sinc}% das amostras com perda de sincronia"
    elif n_sinc or pct_hw >= PCT_SATURADO:
        veredito = "instavel"
        motivo = f"{pct_sinc}% sincronia, {pct_hw}% hardware"
    else:
        veredito, motivo = "estavel", ""

    # Resumo do patamar (médias das amostras de avaliação). A memória e a CPU
    # "por nó" dividem por N + 1 porque o coordenador também é um container.
    resumo.update({
        "veredito": veredito, "motivo": motivo, "t_todos_sincronizados_s": t_sinc,
        "amostras": na, "pct_sincronia": pct_sinc, "pct_hardware": pct_hw, **cont,
        "cpu_host_media": media([a["host"]["cpu_pct"] for a in avaliadas]),
        "cpu_host_max": max((a["host"]["cpu_pct"] for a in avaliadas), default=None),
        "load1_max": max((a["host"]["load1"] for a in avaliadas), default=None),
        "mem_usada_media_mb": media([a["host"]["mem_usada_mb"] for a in avaliadas]),
        "mem_tangle_media_mb": media(mem_tangle),
        "mem_por_no_mb": round(media(mem_tangle) / (n + 1), 1) if mem_tangle else None,
        "cpu_tangle_media_pct": media(cpu_tangle),
        "cpu_por_no_pct": round(media(cpu_tangle) / (n + 1), 2) if cpu_tangle else None,
        "latencia_mediana_ms": statistics.median(lat) if lat else None,
        "swap_max_mb": max((a["host"]["swap_usado_mb"] for a in avaliadas), default=None),
        "containers_externos_max": max((a["host"]["containers_externos"] for a in avaliadas), default=None),
        "fim": datetime.now().isoformat(timespec="seconds"),
    })
    log(f"  Patamar N={n}: {veredito.upper()} {('(' + motivo + ')') if motivo else ''} | "
        f"mem Tangle {resumo['mem_tangle_media_mb']} MB ({resumo['mem_por_no_mb']} MB/container) | "
        f"CPU máquina média {resumo['cpu_host_media']}%")
    return resumo


# =====================================================================
# Principal
# =====================================================================

def main():
    ap = argparse.ArgumentParser(description="T1: escalonamento de nós Hornet numa máquina (roda na máquina do laboratório).")
    ap.add_argument("--nos", type=int, nargs="+", default=[1, 2, 4, 6, 8, 12, 16, 20, 24, 32, 40, 48])
    ap.add_argument("--duracao-min", type=float, default=10, help="monitoramento de cada patamar (padrão 10)")
    ap.add_argument("--aquecimento-min", type=float, default=2, help="início de cada patamar que não entra no veredito (padrão 2)")
    ap.add_argument("--amostra-s", type=float, default=15, help="intervalo entre amostras (padrão 15)")
    ap.add_argument("--coo-intervalo", default="10s", help="intervalo entre milestones (padrão 10s)")
    ap.add_argument("--parar-apos", type=int, default=1, help="para depois de N patamares saturados seguidos (padrão 1)")
    ap.add_argument("--pausa-s", type=float, default=30, help="pausa entre patamares (padrão 30)")
    ap.add_argument("--nome", default=datetime.now().strftime("%Y%m%d_%H%M%S"))
    args = ap.parse_args()

    signal.signal(signal.SIGTERM, ao_sinal)
    signal.signal(signal.SIGINT, ao_sinal)
    signal.signal(signal.SIGHUP, ao_sinal)

    pasta = os.path.join(DIR, "resultados", f"t1_{args.nome}")
    os.makedirs(pasta, exist_ok=True)
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))

    meta = {"teste": "T1 - escalonamento de nós", "nome": args.nome, "parametros": vars(args),
            "criterios": {"limite_milestones": LIMITE_MS, "cpu_alta_pct": CPU_ALTA,
                          "mem_baixa_frac": MEM_BAIXA, "mem_critica_frac": MEM_CRITICA,
                          "swap_crescimento_mb": SWAP_CRESC_MB, "latencia_alta_ms": LATENCIA_ALTA_MS,
                          "pct_saturado": PCT_SATURADO},
            "maquina": info_maquina(), "inicio": datetime.now().isoformat(timespec="seconds"),
            "patamares": [], "estado": "rodando"}
    salvar_meta(pasta, meta)
    log(f"T1 iniciado em {meta['maquina']['hostname']} | N = {args.nos} | resultados em {pasta}")

    saida = Saida(pasta)
    try:
        liberar_rota_peers()
        derrubar_tangle(args)   # sobra de execução anterior

        # Linha de base: a máquina antes de subir qualquer Tangle. O critério
        # de swap compara com ela (a máquina pode já começar usando swap).
        hostmon = Host()
        time.sleep(2)
        amostras = []
        for _ in range(5):
            amostras.append(hostmon.amostra())
            time.sleep(2)
        base = {k: round(statistics.mean(a[k] for a in amostras), 1) for k in amostras[0]}
        base["containers_externos"] = contar_externos()
        meta["linha_base"] = base
        salvar_meta(pasta, meta)
        log(f"Linha de base: CPU {base['cpu_pct']}% | mem usada {base['mem_usada_mb']} MB | "
            f"swap {base['swap_usado_mb']} MB | containers externos {base['containers_externos']}")

        # Um patamar por N, até o primeiro saturado
        t0 = time.time()
        saturados = 0
        for i, n in enumerate(args.nos):
            if parar_pedido:
                break
            resumo = patamar(n, args, saida, hostmon, base, t0)
            saida.gravar("patamares", resumo)
            meta["patamares"].append(resumo)
            salvar_meta(pasta, meta)
            saturados = saturados + 1 if resumo["veredito"] == "saturado" else 0
            if saturados >= args.parar_apos:
                log(f"{saturados} patamar(es) saturado(s) seguido(s): fim do teste.")
                break
            if i < len(args.nos) - 1:
                dormir(args.pausa_s)
        meta["estado"] = "interrompido" if parar_pedido else "concluido"
    except Exception as e:
        meta["estado"] = f"erro: {type(e).__name__}: {e}"
        log(f"ERRO: {type(e).__name__}: {e}")
        raise
    finally:
        # Sempre derruba a Tangle e salva o meta.json, mesmo com erro
        derrubar_tangle(args)
        meta["fim"] = datetime.now().isoformat(timespec="seconds")
        estaveis = [p["n_nos"] for p in meta["patamares"] if p.get("veredito") == "estavel"]
        meta["maior_n_estavel"] = max(estaveis) if estaveis else None
        salvar_meta(pasta, meta)
        if os.path.exists(PIDFILE):
            os.remove(PIDFILE)
        log(f"T1 {meta['estado']}. Maior N estável: {meta['maior_n_estavel']}. Resultados: {pasta}")


if __name__ == "__main__":
    main()
