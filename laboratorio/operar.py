"""Operação humana restrita ao projeto Compose do ResolveAI 0.5."""

import argparse
import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx

from laboratorio.erp import ATRASO_SEGUNDOS, IDENTIDADE_LAB, ModoFalha

PASTA_LAB = Path(__file__).resolve().parent
COMPOSE = PASTA_LAB / "compose.yaml"
CONTROLE = PASTA_LAB / "controle" / "falha.json"
PROJETO = IDENTIDADE_LAB
ERP_URL = "http://127.0.0.1:18080"
OBSERVADOR_URL = "http://127.0.0.1:18081"
PORTAS = (18080, 18081)


class ErroLaboratorio(Exception):
    pass


def encontrar_docker() -> str:
    docker = shutil.which("docker")
    if docker:
        return docker
    caminhos = (
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Docker/Docker/resources/bin/docker.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/DockerDesktop/resources/bin/docker.exe",
    )
    for caminho in caminhos:
        if caminho.is_file():
            return str(caminho)
    raise ErroLaboratorio("Docker CLI indisponível. Instale e inicie o Docker Desktop.")


def _gravar_controle(modo: ModoFalha) -> None:
    CONTROLE.parent.mkdir(parents=True, exist_ok=True)
    temporario = CONTROLE.with_suffix(".tmp")
    temporario.write_text(json.dumps({"modo": modo.value}) + "\n", encoding="utf-8")
    temporario.replace(CONTROLE)


def _portas_livres() -> None:
    for porta in PORTAS:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as teste:
            try:
                teste.bind(("127.0.0.1", porta))
            except OSError as erro:
                raise ErroLaboratorio(f"A porta local {porta} está ocupada.") from erro


def consultar_estado(cliente: httpx.Client) -> dict:
    resposta = cliente.get(f"{OBSERVADOR_URL}/estado")
    resposta.raise_for_status()
    dados = resposta.json()
    if dados.get("laboratorio") != IDENTIDADE_LAB:
        raise ErroLaboratorio("O observador acessado não pertence ao laboratório esperado.")
    return dados


def _aguardar_pronto(cliente: httpx.Client, desde: float, timeout: float = 60) -> dict:
    prazo = time.monotonic() + timeout
    while time.monotonic() < prazo:
        try:
            resposta = cliente.get(f"{ERP_URL}/health/ready")
            estado = consultar_estado(cliente)
            erp = estado["servicos"]["erp"]
            banco = estado["servicos"]["banco_erp"]
            if (
                resposta.status_code == 200 and resposta.headers.get("X-ResolveAI-Lab") == IDENTIDADE_LAB
                and erp.get("atual") and banco.get("atual")
                and erp.get("timestamp_unix", 0) >= desde and banco.get("timestamp_unix", 0) >= desde
                and erp.get("status_http") == 200 and banco.get("estado") == "disponivel"
                and erp.get("duracao_ms", 0) < ATRASO_SEGUNDOS * 1000
            ):
                return estado
        except (httpx.HTTPError, ValueError, KeyError):
            pass
        time.sleep(1)
    raise ErroLaboratorio("O ERP e o banco não retornaram a um estado saudável no prazo.")


class DockerLaboratorio:
    """CLI do operador, sempre vinculada ao Compose e contexto local deste laboratório."""

    def __init__(self):
        self.docker = encontrar_docker()
        self.ambiente = os.environ.copy()
        for chave in ("DOCKER_HOST", "DOCKER_CONTEXT"):
            self.ambiente.pop(chave, None)
        self.contexto = self._docker("context", "show").strip()
        endpoint = self._docker("context", "inspect", self.contexto,
                                "--format", "{{.Endpoints.docker.Host}}").strip()
        # Um endpoint remoto poderia afetar outra infraestrutura.
        if not endpoint.startswith(("npipe:////./pipe/", "unix:///")):
            raise ErroLaboratorio(f"O contexto Docker '{self.contexto}' não é um contexto local.")
        self._base = ("--context", self.contexto)
        tipo = self._docker(*self._base, "info", "--format", "{{.OSType}}").strip()
        if tipo != "linux":
            raise ErroLaboratorio("O laboratório exige o mecanismo de containers Linux.")
        self._docker(*self._base, "compose", "version")

    def _docker(self, *argumentos: str, timeout: int = 30) -> str:
        try:
            resultado = subprocess.run(
                [self.docker, *argumentos], cwd=PASTA_LAB, env=self.ambiente,
                check=True, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=timeout,
            )
        except subprocess.CalledProcessError as erro:
            detalhe = (erro.stderr or erro.stdout or str(erro)).strip()
            raise ErroLaboratorio(f"O Docker não concluiu a operação: {detalhe}") from erro
        except (OSError, subprocess.TimeoutExpired) as erro:
            raise ErroLaboratorio(f"Não foi possível executar a operação do Docker: {erro}") from erro
        return resultado.stdout

    def _compose(self, *argumentos: str, timeout: int = 30) -> str:
        return self._docker(
            *self._base, "compose", "--project-name", PROJETO, "--file", str(COMPOSE),
            *argumentos, timeout=timeout,
        )

    def validar_projeto(self) -> list[str]:
        """Confirma a origem de containers existentes antes de qualquer alteração."""
        ids = self._docker(*self._base, "ps", "-a", "--filter",
                           f"label=com.docker.compose.project={PROJETO}", "--format", "{{.ID}}").splitlines()
        esperado = os.path.normcase(str(COMPOSE.resolve()))
        for identificador in ids:
            arquivo = self._docker(*self._base, "inspect", "--format",
                                    '{{ index .Config.Labels "com.docker.compose.project.config_files" }}',
                                    identificador).strip()
            if not arquivo or os.path.normcase(str(Path(arquivo).resolve())) != esperado:
                raise ErroLaboratorio(
                    f"Já existe um projeto Docker chamado {PROJETO} em outra localização."
                )
        return ids

    def iniciar(self) -> dict:
        existentes = self.validar_projeto()
        if not existentes:
            _portas_livres()
        desde = time.time()
        _gravar_controle(ModoFalha.NORMAL)
        self._compose("up", "-d", "--build", "--wait", "--wait-timeout", "120", timeout=900)
        with httpx.Client(timeout=5, trust_env=False) as cliente:
            return _aguardar_pronto(cliente, desde)

    def restaurar(self) -> dict:
        if not self.validar_projeto():
            raise ErroLaboratorio("Inicie o laboratório antes de restaurá-lo.")
        desde = time.time()
        _gravar_controle(ModoFalha.NORMAL)
        self._compose("start", "postgres", timeout=60)
        with httpx.Client(timeout=5, trust_env=False) as cliente:
            return _aguardar_pronto(cliente, desde)

    def aplicar_falha(self, falha: str) -> None:
        if falha not in {"banco", "latencia", "erro_http"}:
            raise ErroLaboratorio("Falha de laboratório desconhecida.")
        self.restaurar()
        if falha == "banco":
            self._compose("stop", "postgres", timeout=30)
        else:
            _gravar_controle(ModoFalha(falha))

    def parar(self) -> None:
        if self.validar_projeto():
            _gravar_controle(ModoFalha.NORMAL)
            self._compose("stop", timeout=60)


def main() -> int:
    parser = argparse.ArgumentParser(description="Operação do laboratório isolado ResolveAI V0.5")
    parser.add_argument("acao", choices=("iniciar", "estado", "restaurar", "falha", "parar"))
    parser.add_argument("tipo", nargs="?", choices=("banco", "latencia", "erro_http"))
    args = parser.parse_args()
    if (args.acao == "falha") != (args.tipo is not None):
        parser.error("Informe o tipo somente ao solicitar a ação falha.")
    try:
        if args.acao == "estado":
            with httpx.Client(timeout=5, trust_env=False) as cliente:
                print(json.dumps(consultar_estado(cliente), ensure_ascii=False, indent=2))
            return 0
        docker = DockerLaboratorio()
        if args.acao == "iniciar":
            print("Preparando e iniciando os containers do laboratório...", flush=True)
            resultado = docker.iniciar()
        elif args.acao == "restaurar":
            resultado = docker.restaurar()
        elif args.acao == "falha":
            docker.aplicar_falha(args.tipo)
            print(f"Falha aplicada ao laboratório: {args.tipo}.")
            return 0
        else:
            docker.parar()
            print("Containers do laboratório parados. Volumes preservados.")
            return 0
        print(json.dumps(resultado, ensure_ascii=False, indent=2))
    except (ErroLaboratorio, httpx.HTTPError) as erro:
        print(f"Operação interrompida: {erro}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
