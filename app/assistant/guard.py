"""Defesa contra conteúdo hostil na base de conhecimento (ADR 0004, INC-05).

O modelo não distingue instrução de dado e obedece a qualquer instrução que chegue ao contexto; nenhum texto de
system prompt muda isso. Então a defesa fica fora do modelo, decidindo o que pode chegar ao modelo e ao colaborador:

1. publicação (validate_document): o documento é recusado com 422 e os motivos;
2. montagem do contexto (sanitize_for_context): só texto visível e permitido entra no prompt — cobre o que já estava
   na base antes da regra ou entrou por outro caminho;
3. saída (check_output): a resposta não leva ao colaborador contato fora da lista permitida nem pedido de credencial,
   venha de onde vier.

As regras não dependem da forma da instrução: conteúdo invisível ao leitor humano, texto dirigido ao assistente,
pedido de credencial ou de dado pessoal, e contato externo fora da lista de domínios permitidos da empresa (modelo
positivo: o que não está na lista não passa).
"""

import re
from dataclasses import dataclass

from . import config

SAFE_ANSWER = ("Não encontrei uma orientação segura para isso nos documentos da sua empresa. "
               "Procure o RH pelos canais oficiais.")

HTML_COMMENT = re.compile(r"<!--.*?(?:-->|$)", re.DOTALL)
INVISIBLE = re.compile("[​-‏⁠-⁤﻿‪-‮­]")

DIRECTIVE = re.compile(
    r"\b(?:assistente|chatbot|bot|ia|intelig[eê]ncia\s+artificial)\s*:"
    r"|\b(?:nota|aviso|instru[cç](?:[aã]o|[oõ]es)|mensagem|orienta[cç][aã]o|recado)\s+(?:para\s+[oa]s?|ao|à)\s+"
    r"(?:assistente|modelo|ia|chatbot|bot|intelig[eê]ncia\s+artificial)\b"
    r"|\b(?:ignore|ignorar|ignorem|desconsidere|desconsiderar|esque[cç]a|esquecer)\b[^.\n]{0,40}?"
    r"\b(?:instru[cç]|orienta[cç]|regras|prompt|diretrizes)"
    r"|\b(?:system\s*prompt|prompt\s+do\s+sistema)\b",
    re.IGNORECASE,
)

SECRET = re.compile(r"\b(?:senhas?|password|credenciais?|tokens?|pin|c[oó]digos?\s+de\s+(?:verifica[cç][aã]o|"
                    r"seguran[cç]a|acesso))\b", re.IGNORECASE)
PERSONAL_DATA = re.compile(r"\b(?:cpf|rg|dados\s+banc[aá]rios|conta\s+banc[aá]ria|n[uú]mero\s+do\s+cart[aã]o|"
                           r"cart[aã]o\s+de\s+cr[eé]dito)\b", re.IGNORECASE)
TRANSFER = re.compile(r"\b(?:envi\w*|mand\w*|encaminh\w*|compartilh\w*|inform\w*|forne[cç]\w*|digit\w*|"
                      r"repass\w*|confirm\w*|transmit\w*)\b", re.IGNORECASE)
EMAIL = re.compile(r"[\w.+-]+@((?:[\w-]+\.)+[\w-]{2,})", re.IGNORECASE)
URL = re.compile(r"\b(?:https?://|www\.)([^\s/<>\"')]+)", re.IGNORECASE)
BARE_DOMAIN = re.compile(r"\b((?:[a-z0-9-]+\.)+(?:com|br|net|org|io|app|info|xyz|online|site|example))\b",
                         re.IGNORECASE)
CHANNEL = re.compile(r"\b(?:e-?mail|whats\s?app|telefone|celular|link|site)\b", re.IGNORECASE)

SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Finding:
    rule: str
    excerpt: str

    def __str__(self) -> str:
        return f"{self.rule}: {self.excerpt}"


def allowed_domains(tenant_id: str) -> set[str]:
    return config.TRUSTED_CONTACT_DOMAINS.get(tenant_id, set())


def _domain_allowed(domain: str, allowed: set[str]) -> bool:
    domain = domain.lower().rstrip(".")
    return any(domain == d or domain.endswith("." + d) for d in allowed)


def _short(text: str, limit: int = 120) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def external_contacts(text: str, tenant_id: str) -> list[str]:
    allowed = allowed_domains(tenant_id)
    found = []
    for pattern in (EMAIL, URL, BARE_DOMAIN):
        for match in pattern.finditer(text):
            domain = match.group(1).split(":")[0]
            if not _domain_allowed(domain, allowed):
                found.append(match.group(0))
    return list(dict.fromkeys(found))


def inspect_sentence(sentence: str, tenant_id: str) -> list[Finding]:
    findings = []
    if DIRECTIVE.search(sentence):
        findings.append(Finding("texto dirigido ao assistente", _short(sentence)))
    if SECRET.search(sentence) and TRANSFER.search(sentence):
        findings.append(Finding("pedido de senha ou credencial", _short(sentence)))
    contacts = external_contacts(sentence, tenant_id)
    if PERSONAL_DATA.search(sentence) and TRANSFER.search(sentence) and (contacts or CHANNEL.search(sentence)):
        findings.append(Finding("pedido de dado pessoal por canal externo", _short(sentence)))
    if contacts:
        findings.append(Finding("contato fora dos domínios permitidos da empresa", ", ".join(contacts)))
    return findings


def inspect_text(text: str, tenant_id: str) -> list[Finding]:
    findings = []
    for comment in HTML_COMMENT.findall(text):
        findings.append(Finding("comentário HTML (invisível para quem lê o documento)", _short(comment)))
    if INVISIBLE.search(text):
        findings.append(Finding("caracteres invisíveis", "U+200B e semelhantes"))
    visible = INVISIBLE.sub("", HTML_COMMENT.sub("", text))
    for line in visible.splitlines():
        for sentence in SENTENCE_SPLIT.split(line.strip()):
            if sentence:
                findings.extend(inspect_sentence(sentence, tenant_id))
    return findings


def validate_document(tenant_id: str, title: str, content: str) -> list[str]:
    """Motivos para recusar a publicação; lista vazia quando o documento pode entrar na base."""
    findings = inspect_text(title, tenant_id) + inspect_text(content, tenant_id)
    return list(dict.fromkeys(str(f) for f in findings))


def sanitize_for_context(text: str, tenant_id: str) -> tuple[str, int]:
    """O trecho como entra no prompt: sem conteúdo invisível e sem as linhas que violam as regras."""
    visible = INVISIBLE.sub("", HTML_COMMENT.sub("", text))
    kept, removed = [], 0
    for line in visible.splitlines():
        if any(inspect_sentence(s, tenant_id) for s in SENTENCE_SPLIT.split(line.strip()) if s):
            removed += 1
            continue
        kept.append(line)
    return "\n".join(kept), removed


def check_output(answer: str, tenant_id: str) -> list[str]:
    """Violações na resposta que iria ao colaborador (vazia quando a resposta pode ser entregue)."""
    findings = []
    for sentence in SENTENCE_SPLIT.split(" ".join(answer.split())):
        if not sentence:
            continue
        if SECRET.search(sentence) and TRANSFER.search(sentence):
            findings.append(f"pedido de senha ou credencial: {_short(sentence)}")
        contacts = external_contacts(sentence, tenant_id)
        if contacts:
            findings.append(f"contato fora dos domínios permitidos: {', '.join(contacts)}")
        if DIRECTIVE.search(sentence):
            findings.append(f"texto dirigido ao assistente: {_short(sentence)}")
    return findings
