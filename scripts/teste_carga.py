"""
T2/T3 - Carga progressiva de mensagens. Executado na máquina local.

Envia o t2_carga/remoto_t2.py (e o remoto_t1.py, do qual ele depende) para a
máquina do laboratório e o inicia em segundo plano (via controle_remoto.py).
O teste continua na máquina mesmo depois que o terminal local é fechado.

Comandos:
  python3 teste_carga.py iniciar --senha                         # T2: 8 nós, taxas 1 2 5 10 20 50 100 200 msg/s
  python3 teste_carga.py iniciar --senha --nos 4 16 48 96        # T3: repete para cada N
  python3 teste_carga.py status  --senha                         # andamento + tabela de patamares
  python3 teste_carga.py baixar  --senha                         # copia os resultados para resultados/t2/
  python3 teste_carga.py parar   --senha                         # interrompe e derruba a Tangle

Opções do 'iniciar' (repassadas ao remoto_t2.py):
  --nos 8 ...           quantidades de nós (uma Tangle nova para cada)
  --taxas 1 2 5 ...     mensagens por segundo (um patamar por taxa)
  --duracao-min 5       duração de cada taxa
  --aquecimento-min 1   início de cada taxa que não entra no veredito
  --amostra-s 15        intervalo entre amostras
  --coo-intervalo 10s   intervalo entre milestones do coordenador
  --tam-dados 256       bytes de dados por mensagem
  --parar-apos 1        passa ao próximo N depois de X taxas saturadas seguidas
  --nome NOME           nome da execução (padrão: data e hora)

Arquivos na máquina: ~/estagio_larsid/t2/ (log em t2.log, resultados em resultados/).
Não roda junto com o T1 na mesma máquina (o 'iniciar' recusa).
"""

import os

import controle_remoto as cr


def adicionar_opcoes(p):
    """Opções do comando 'iniciar'."""
    p.add_argument("--nos", type=int, nargs="+")
    p.add_argument("--taxas", type=float, nargs="+")
    p.add_argument("--duracao-min", type=float, default=5)
    p.add_argument("--aquecimento-min", type=float, default=1)
    p.add_argument("--amostra-s", type=float, default=15)
    p.add_argument("--coo-intervalo", default="10s")
    p.add_argument("--tam-dados", type=int, default=256)
    p.add_argument("--parar-apos", type=int, default=1)


def montar_opcoes(args):
    """Transforma as opções em argumentos para o remoto_t2.py."""
    o = ["--duracao-min", args.duracao_min, "--aquecimento-min", args.aquecimento_min,
         "--amostra-s", args.amostra_s, "--coo-intervalo", args.coo_intervalo,
         "--tam-dados", args.tam_dados, "--parar-apos", args.parar_apos]
    if args.nos:
        o += ["--nos", *args.nos]
    if args.taxas:
        o += ["--taxas", *args.taxas]
    return o


# Descrição do teste para o controle_remoto.py
T2 = cr.Teste(
    sigla="t2",
    titulo="T2/T3: carga progressiva",
    arquivos={
        os.path.join(cr.DIR_AQUI, "t2_carga", "remoto_t2.py"): "remoto_t2.py",
        os.path.join(cr.DIR_AQUI, "t1_escalonamento", "remoto_t1.py"): "remoto_t1.py",
    },
    adicionar_opcoes=adicionar_opcoes,
    montar_opcoes=montar_opcoes,
)

if __name__ == "__main__":
    cr.main(T2)
