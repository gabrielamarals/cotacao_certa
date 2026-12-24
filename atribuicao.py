"""Contrafactuais N2 para avaliação offline. O agente não recebe o gabarito."""

from types import SimpleNamespace

from diagnostico import validar_diagnostico
from grafo import proxima_lacuna
from incidentes import ErroIncidente
from investigacao import MAX_CHAMADAS_N2, ResultadoInvestigacao


def causa(diagnostico):
    item = diagnostico["causa_raiz"]
    return {campo: item[campo] for campo in ("codigo", "servico")} if item else None


def _validar(resultado, observacoes, fontes):
    diagnostico = resultado.diagnostico
    return validar_diagnostico(diagnostico["relato"], resultado.instante_validacao, observacoes,
                               fontes, None, real=diagnostico["ambiente"] == "real").diagnostico


def _classificar_propostas(resultado, observacoes):
    hipoteses = {(h["codigo"], h["servico"]): h for h in resultado.diagnostico["hipoteses"]}
    propostas = []
    for item in (resultado.proposta or {}).get("hipoteses", []):
        hipotese = hipoteses.get((item["codigo"], item["servico"]))
        ids = set(item["evidencias"])
        if ids - observacoes.keys():
            situacao = "referencias_invalidas"
        elif hipotese is None:
            situacao = "fora_do_catalogo_ou_componente"
        elif hipotese["evidencias_contrarias"]:
            situacao = "contraditoria"
        elif not ids or not ids.intersection(hipotese["evidencias"]):
            situacao = "sem_apoio_citado"
        else:
            situacao = hipotese["classificacao"]
        propostas.append({**item, "avaliacao": situacao})
    return propostas


def medir_contribuicao(resultado: ResultadoInvestigacao, esperado: dict) -> dict:
    """Recalcula a conclusão no mesmo instante e com as mesmas evidências, sem a síntese."""
    if not resultado.instante_validacao:
        return {}
    diag = resultado.diagnostico
    observacoes = {e["id"]: e for e in diag["evidencias"]}
    fontes = {f["id"]: f for f in diag["fontes_rag"]}
    sem = _validar(resultado, observacoes, fontes)
    decisivas = set((diag["causa_raiz"] or {}).get("evidencias", []))
    origens = {"modelo": [], "controlador": [], "ambas": [], "desconhecida": []}
    for referencia in sorted(decisivas):
        autores = {"modelo" if c["origem"].startswith("modelo") else "controlador"
                   for c in resultado.chamadas if referencia in c["evidencias"]}
        categoria = "ambas" if len(autores) > 1 else next(iter(autores), "desconhecida")
        origens[categoria].append(referencia)
    propostas = _classificar_propostas(resultado, observacoes)
    alvo = esperado["causa"]
    acertou = any((h["codigo"], h["servico"]) == (alvo["codigo"], alvo["servico"])
                  for h in propostas) if alvo else None
    sem_hipoteses = {(h["codigo"], h["servico"]) for h in sem["hipoteses"]}
    sem_passos = {p["acao"] for p in sem["proximos_passos"]}
    return {
        "causa_sem_sintese": causa(sem), "causa_mudou": causa(sem) != causa(diag),
        "modelo_acertou_causa": acertou, "sintese_recebida": resultado.proposta is not None,
        "propostas": propostas, "evidencias_causa": origens,
        "hipoteses_adicionadas": [h["codigo"] for h in diag["hipoteses"]
                                  if (h["codigo"], h["servico"]) not in sem_hipoteses],
        "passos_adicionados": [p["acao"] for p in diag["proximos_passos"] if p["acao"] not in sem_passos],
        "chamadas_modelo": sum(c["origem"].startswith("modelo") for c in resultado.chamadas),
        "chamadas_controlador": sum(not c["origem"].startswith("modelo") for c in resultado.chamadas),
    }


def coleta_deterministica(resultado, simulador=None):
    """Reexecuta a cobertura a partir do primeiro alvo observado, sem planejador nem síntese.

    Na simulação, consulta o snapshot original. No laboratório, só reproduz leituras
    presentes no registro; uma lacuna indisponível torna a comparação parcial.
    """
    alvo = next((c["servico_resolvido"] for c in resultado.chamadas
                 if c["origem"].startswith("modelo") and c["ok"] and c["servico_resolvido"]), None)
    if not alvo:
        return {"estado": "sem_alvo"}
    real = resultado.diagnostico["ambiente"] == "real"
    if not real and simulador is None:
        return {"estado": "sem_snapshot", "alvo": alvo}
    arquivo = {e["id"]: e for e in resultado.diagnostico["evidencias"]}
    documentos = {f["id"]: f for f in resultado.diagnostico["fontes_rag"]}
    fonte = SimpleNamespace(instante=resultado.instante_validacao)
    contexto = SimpleNamespace(infraestrutura=fonte, infraestrutura_real=fonte if real else None)
    estado = {"relato": resultado.diagnostico["relato"], "alvos": [alvo], "observacoes": {},
              "fontes": {}, "chamadas": []}
    chamada = ("consultar_status_servico", {"servico": alvo})
    while chamada and len(estado["chamadas"]) < MAX_CHAMADAS_N2:
        nome, argumentos = chamada
        if real or nome == "buscar_documentacao":
            gravada = next((c for c in resultado.chamadas if c["ferramenta"] == nome and
                            c["argumentos"] == argumentos and c["ok"]), None)
            if gravada is None:
                return {"estado": "parcial", "alvo": alvo, "ausente": nome, "argumentos": argumentos}
            ids = gravada["evidencias"]
            evidencias = [arquivo[i] for i in ids if i in arquivo]
            estado["fontes"].update({i: documentos[i] for i in ids if i in documentos})
            servico = gravada["servico_resolvido"]
        else:
            try:
                retorno = getattr(simulador, nome)(**argumentos)
            except ErroIncidente:
                return {"estado": "parcial", "alvo": alvo, "ausente": nome, "argumentos": argumentos}
            evidencias = retorno["evidencias"]
            servico = retorno.get("servico")
        estado["observacoes"].update({e["id"]: e for e in evidencias})
        estado["chamadas"].append({"ferramenta": nome, "argumentos": argumentos, "servico_resolvido": servico})
        chamada = proxima_lacuna(estado, contexto)
    diag = _validar(resultado, estado["observacoes"], estado["fontes"])
    return {"estado": "limite" if chamada else "completa", "alvo": alvo, "causa": causa(diag),
            "impacto": diag["servicos_afetados"], "chamadas": len(estado["chamadas"]),
            "mesma_causa": causa(diag) == causa(resultado.diagnostico),
            "mesmo_impacto": diag["servicos_afetados"] == resultado.diagnostico["servicos_afetados"]}
