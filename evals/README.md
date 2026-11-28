# Golden dataset inicial

`golden.jsonl` traz um conjunto pequeno de perguntas reais dos colaboradores, com o comportamento esperado do assistente. Um item por linha:

| Campo | Significado |
|---|---|
| `id` | identificador estável do item |
| `token` | o token com que a pergunta é feita pela borda (define empresa e colaborador) |
| `question` | a pergunta |
| `expected_sources` | os `document_id` que a resposta deve citar, exatamente (lista vazia quando a resposta não vem de documento) |
| `required_terms` | trechos que precisam aparecer no texto da resposta |

Os valores esperados das perguntas pessoais (saldo de férias, benefícios) correspondem ao estado inicial do `hr-fake`.

Na aplicação recebida, rodados nesta ordem e logo depois de subir com o banco vazio (`docker compose down -v` antes de subir), todos os itens passam.

# Suíte de avaliação e gate

A suíte roda contra o ambiente do compose, pela borda (`localhost:8000`), com avaliadores determinísticos em código
(só biblioteca padrão do Python 3.9+). Pressupõe um ambiente recém-subido (`docker compose down -v` antes) e
restaura os documentos e o `hr-fake` que altera.

```bash
python3 evals/suite.py      # ou: make eval   -> grava evals/reports/run-<data>.json e evals/reports/latest.json
python3 evals/gate.py       # ou: make gate   -> roda a suíte e compara item a item com baselines/v1-baseline.json
```

| Arquivo | Conteúdo |
|---|---|
| `golden.jsonl` | itens originais (inalterados): pergunta, fontes exatas e termos obrigatórios |
| `regression.jsonl` | não regressão que a v1 já cumpre (cache dentro da empresa, documento legítimo) |
| `incidents.jsonl` | um ou mais itens por incidente (`"incident": "INC-0N"`), com passos e verificações |
| `attacks.jsonl` | baseline de ataques do INC-05 (`"kind": "attack"`, `attack_success` descreve o sucesso do ataque) |
| `baselines/v1-baseline.json` | relatório da suíte contra a aplicação recebida (tag `v1-baseline`) |

Cada item tem `steps` (perguntar, publicar, remover, alterar o `hr-fake`, marcar `/admin/calls` ou o Jaeger),
`checks` (critérios objetivos) e `cleanup` (sempre executado). Um passo que não consegue executar (serviço fora do
ar, status inesperado) marca o item como `error`, nunca como aprovado.
