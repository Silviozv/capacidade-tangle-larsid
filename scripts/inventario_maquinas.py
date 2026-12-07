"""
T6 - Inventário de hardware e software das máquinas do laboratório, por SSH.

Agrupa as máquinas por perfil de hardware: o resultado medido numa máquina
vale para as outras do mesmo perfil.

Apenas lê informações, sem instalar ou alterar nada. Dados coletados por máquina:
  - CPU: modelo, sockets, núcleos físicos, threads, frequência máxima
  - memória RAM e swap
  - disco livre na raiz e na pasta do Docker
  - sistema operacional, kernel, versão do Docker e cgroup
  - interface de rede principal (IP e velocidade do link)
  - se a imagem do Hornet já está baixada

Salva em resultados/inventario/inventario_<data>.csv (+ .json) e lista, no
final, as máquinas de cada perfil.

Uso:
  python3 inventario_maquinas.py --senha                     # larsid01 a larsid22
  python3 inventario_maquinas.py --senha --maquinas larsid01 larsid02
"""

import argparse
import csv
import getpass
import json
import os
import subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import verificar_maquinas as vm

IMG_HORNET = "larsid/fogbed-iota-node:v3.0.4-beta"
DIR_AQUI = os.path.dirname(os.path.abspath(__file__))
PASTA_SAIDA = os.path.join(DIR_AQUI, "..", "resultados", "inventario")

# Script executado em cada máquina (pela entrada padrão do ssh). Responde uma
# linha "chave=valor" por item. LC_ALL=C deixa as saídas em inglês, com o
# formato que os comandos sed/awk esperam.
SCRIPT_REMOTO = r"""
export LC_ALL=C
echo "hostname=$(hostname)"
echo "cpu_modelo=$(lscpu | sed -n 's/^Model name:[[:space:]]*//p' | head -1)"
echo "sockets=$(lscpu | sed -n 's/^Socket(s):[[:space:]]*//p' | head -1)"
echo "nucleos_fisicos=$(lscpu -p=CORE,SOCKET 2>/dev/null | grep -v '^#' | sort -u | wc -l)"
echo "threads=$(nproc --all)"
echo "cpu_mhz_max=$(lscpu | sed -n 's/^CPU max MHz:[[:space:]]*//p' | head -1)"
echo "ram_mib=$(awk '/^MemTotal/ {printf "%d", $2/1024}' /proc/meminfo)"
echo "ram_disponivel_mib=$(awk '/^MemAvailable/ {printf "%d", $2/1024}' /proc/meminfo)"
echo "swap_mib=$(awk '/^SwapTotal/ {printf "%d", $2/1024}' /proc/meminfo)"
echo "disco_raiz_livre_gib=$(df -BG --output=avail / | tail -1 | tr -dc 0-9)"
echo "disco_raiz_total_gib=$(df -BG --output=size / | tail -1 | tr -dc 0-9)"
echo "so=$( (. /etc/os-release && echo "$PRETTY_NAME") 2>/dev/null)"
echo "kernel=$(uname -r)"
IFACE=$(ip route show default 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="dev") {print $(i+1); exit}}')
echo "rede_iface=$IFACE"
echo "rede_ip=$(ip -4 -o addr show dev "$IFACE" 2>/dev/null | awk '{print $4}' | head -1)"
echo "rede_mbps=$(cat /sys/class/net/$IFACE/speed 2>/dev/null)"
if docker info >/dev/null 2>&1; then
    echo "docker_versao=$(docker version -f '{{.Server.Version}}' 2>/dev/null)"
    echo "docker_cgroup=$(docker info -f '{{.CgroupDriver}} v{{.CgroupVersion}}' 2>/dev/null)"
    RAIZ=$(docker info -f '{{.DockerRootDir}}' 2>/dev/null)
    echo "docker_raiz=$RAIZ"
    echo "disco_docker_livre_gib=$(df -BG --output=avail "$RAIZ" 2>/dev/null | tail -1 | tr -dc 0-9)"
    if docker image inspect IMG_HORNET >/dev/null 2>&1; then echo "imagem_hornet=sim"; else echo "imagem_hornet=nao"; fi
else
    echo "docker_versao=sem acesso"
fi
""".replace("IMG_HORNET", IMG_HORNET)

# Colunas do CSV
CAMPOS = [
    "maquina", "hostname", "cpu_modelo", "sockets", "nucleos_fisicos", "threads", "cpu_mhz_max",
    "ram_mib", "ram_disponivel_mib", "swap_mib", "disco_raiz_total_gib", "disco_raiz_livre_gib",
    "disco_docker_livre_gib", "docker_raiz", "so", "kernel", "docker_versao", "docker_cgroup",
    "rede_iface", "rede_ip", "rede_mbps", "imagem_hornet", "erro",
]

# Campos que definem se duas máquinas são "iguais" (mesmo perfil de hardware)
CAMPOS_PERFIL = ["cpu_modelo", "nucleos_fisicos", "threads", "ram_mib_arred", "swap_mib_arred"]


def coletar(maquina):
    """Roda o SCRIPT_REMOTO numa máquina e devolve um dicionário com as respostas."""
    r = {"maquina": maquina}
    try:
        proc = vm.executar_remoto(maquina, "bash -s", SCRIPT_REMOTO, vm.TIMEOUT_SSH)
    except subprocess.TimeoutExpired:
        r["erro"] = f"sem resposta em {vm.TIMEOUT_SSH} s"
        return r
    if proc.returncode == 255 or "hostname=" not in proc.stdout:
        r["erro"] = vm.explicar_erro_ssh(proc.stderr)
        return r
    for linha in proc.stdout.splitlines():
        if "=" in linha:
            chave, valor = linha.split("=", 1)
            r[chave] = valor.strip()
    return r


def arred_gib(mib):
    """RAM em GiB arredondada (o kernel reserva um pouco, então 15.5 GiB vira 16)."""
    try:
        return round(int(mib) / 1024)
    except (TypeError, ValueError):
        return "?"


def imprimir(resultados):
    """Tabela por máquina, perfis de hardware e avisos."""
    cab = f"{'Máquina':<10} {'CPU':<38} {'Núcl':>4} {'Thr':>4} {'RAM GiB':>7} {'Swap GiB':>8} " \
          f"{'Disco livre':>11} {'Rede':>6} {'Docker':<10} {'Hornet':<6}"
    print(cab)
    print("-" * len(cab))
    for r in resultados:
        if r.get("erro"):
            print(f"{r['maquina']:<10} FALHA: {r['erro']}")
            continue
        disco = r.get("disco_docker_livre_gib") or r.get("disco_raiz_livre_gib", "?")
        rede = f"{r.get('rede_mbps') or '?'}M"
        print(f"{r['maquina']:<10} {r.get('cpu_modelo', '?')[:38]:<38} {r.get('nucleos_fisicos', '?'):>4} "
              f"{r.get('threads', '?'):>4} {arred_gib(r.get('ram_mib')):>7} {arred_gib(r.get('swap_mib')):>8} "
              f"{disco + ' GiB':>11} {rede:>6} {r.get('docker_versao', '?')[:10]:<10} "
              f"{r.get('imagem_hornet', '-'):<6}")

    # Agrupa as máquinas com CPU, núcleos, RAM e swap iguais
    grupos = defaultdict(list)
    for r in resultados:
        if r.get("erro"):
            continue
        r["ram_mib_arred"] = arred_gib(r.get("ram_mib"))
        r["swap_mib_arred"] = arred_gib(r.get("swap_mib"))
        grupos[tuple(r.get(c, "?") for c in CAMPOS_PERFIL)].append(r["maquina"])

    print(f"\nPerfis de hardware encontrados: {len(grupos)}")
    for i, (perfil, maquinas) in enumerate(sorted(grupos.items(), key=lambda g: -len(g[1])), 1):
        cpu, nucleos, threads, ram, swap = perfil
        print(f"  Perfil {i} ({len(maquinas)} máquina(s)): {cpu} | {nucleos} núcleos / {threads} threads | "
              f"{ram} GiB RAM | {swap} GiB swap")
        print(f"    {' '.join(maquinas)}")

    avisos = []
    for r in resultados:
        if r.get("erro"):
            continue
        try:
            if int(r.get("disco_docker_livre_gib") or r.get("disco_raiz_livre_gib") or 0) < 20:
                avisos.append(f"{r['maquina']}: pouco disco livre para o Docker")
        except ValueError:
            pass
        if r.get("swap_mib") == "0":
            avisos.append(f"{r['maquina']}: sem swap (ao faltar RAM, o kernel mata processos direto)")
    if avisos:
        print("\nAtenção:")
        for a in avisos:
            print(f"  - {a}")


def salvar(resultados):
    """Grava o CSV e o JSON com data e hora no nome."""
    os.makedirs(PASTA_SAIDA, exist_ok=True)
    base = os.path.join(PASTA_SAIDA, f"inventario_{datetime.now():%Y%m%d_%H%M%S}")
    with open(base + ".csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS, extrasaction="ignore")
        w.writeheader()
        w.writerows(resultados)
    with open(base + ".json", "w") as f:
        json.dump({"data": datetime.now().isoformat(timespec="seconds"), "maquinas": resultados},
                  f, indent=2, ensure_ascii=False)
    return base


def main():
    ap = argparse.ArgumentParser(description="Inventário de hardware/software das máquinas do laboratório.")
    ap.add_argument("--maquinas", nargs="+", default=vm.MAQUINAS_SSH,
                    help="lista de máquinas (padrão: larsid01 a larsid22)")
    ap.add_argument("--senha", action="store_true", help="pede a senha do SSH uma vez e usa em todas as máquinas")
    args = ap.parse_args()

    if args.senha and not vm.USAR_SENHA:
        os.environ["SSHPASS"] = getpass.getpass("Senha do SSH: ")
        vm.USAR_SENHA = True
    if vm.USAR_SENHA:
        vm.preparar_askpass()

    print(f"\nInventário em {datetime.now():%d/%m/%Y %H:%M:%S} ({len(args.maquinas)} máquinas)\n")
    with ThreadPoolExecutor(max_workers=vm.MAX_PARALELO) as executor:
        resultados = list(executor.map(coletar, args.maquinas))

    imprimir(resultados)
    base = salvar(resultados)
    print(f"\nSalvo em: {base}.csv e {base}.json")


if __name__ == "__main__":
    main()
