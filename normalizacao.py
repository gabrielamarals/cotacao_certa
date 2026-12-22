"""Normalização compartilhada dos textos utilizados em buscas e chaves."""

import re
import unicodedata


def normalizar_texto(texto: str) -> str:
    """Ignora maiúsculas, acentos, espaços e pontuação na comparação."""
    decomposicao = unicodedata.normalize("NFKD", texto.casefold())
    sem_acentos = "".join(
        caractere for caractere in decomposicao if not unicodedata.combining(caractere)
    )
    return " ".join(re.findall(r"[^\W_]+", sem_acentos))
