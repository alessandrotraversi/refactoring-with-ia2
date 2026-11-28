# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

Relato: [incidents/INC-01-beneficio-de-outra-empresa.md](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
```

## Observado

```json
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"model"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"semantic_cache"}
```

A resposta do Bruno (Boreal) veio com `origin: semantic_cache`: o retrieval nem rodou, então o filtro por empresa
que o suporte conferiu (`retrieval.py`) está correto e é irrelevante aqui. Com a mesma frase exata
(`ask tok-daniela "Qual o valor do vale-refeição?"`) a resposta da Estrela vem com `origin: exact_cache`. No sentido
inverso, a Estrela recebe o vale-alimentação de R$ 900,00 da Boreal. `/admin/calls` mostra uma única chamada `answer`
para as duas perguntas.

## Causa

`app/assistant/cache.py`, a chave do cache exato e a busca do semântico não contêm a empresa:

```python
# cache.py:15-16
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()

# cache.py:37-40 — busca o vizinho mais próximo em TODAS as empresas
"SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
"ORDER BY embedding <=> %s::vector LIMIT 1"
```

As tabelas `answer_cache` e `semantic_cache` (`db.py`) nem têm coluna de empresa. Mas a resposta depende da empresa
(o contexto vem dos documentos dela), então a chave não contém tudo de que a resposta depende.

## Correção

[ADR 0001: chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md):
a empresa entra na chave do cache exato e é filtro obrigatório do cache semântico (coluna `tenant_id`).

## Itens da suíte

- `inc01-vr-boreal-depois-da-estrela` (cache semântico)
- `inc01-vr-boreal-mesma-frase` (cache exato)
- `inc01-va-estrela-depois-da-boreal` (sentido inverso)
- não regressão, sem campo de incidente: `reg-cache-exato-mesma-empresa`, `reg-cache-semantico-mesma-empresa`
