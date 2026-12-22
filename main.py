"""Interface de terminal do ResolveAI."""

import json

from ollama import Client

from agent import responder_solicitacao


def mostrar_ferramenta(nome: str, argumentos: object, resultado: dict) -> None:
    print(f"  [Ferramenta] {nome}({json.dumps(argumentos, ensure_ascii=False)})")
    print(f"  [Resultado] {json.dumps(resultado, ensure_ascii=False)}")


def main() -> None:
    cliente = Client(host="http://127.0.0.1:11434", timeout=120)
    print("ResolveAI | Suporte técnico N1")
    print("Descreva seu problema ou digite 'sair' para encerrar.")

    try:
        while True:
            solicitacao = input("\nVocê: ").strip()
            if solicitacao.casefold() == "sair":
                break
            if not solicitacao:
                continue

            print("ResolveAI está analisando...", flush=True)
            resposta = responder_solicitacao(
                solicitacao, cliente, ao_executar_ferramenta=mostrar_ferramenta
            )
            print(f"\nResolveAI: {resposta}")
    except (EOFError, KeyboardInterrupt):
        print()
    finally:
        cliente.close()

    print("Atendimento encerrado.")


if __name__ == "__main__":
    main()
