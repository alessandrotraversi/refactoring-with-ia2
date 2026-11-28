# 0005. Telemetria por etapa, captura de conteúdo por ambiente e redação no Collector

- Status: aceita
- Data: 2026-11-28
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

Os traces de produção no Jaeger tinham CPF e salário dos colaboradores (`app.prompt` carregava o bloco do
`hr-fake`), além da pergunta e da resposta, guardados por semanas e acessíveis a toda a engenharia. Ao mesmo tempo,
o suporte precisa ver o que o assistente recebeu para investigar reclamações, e um span único por requisição não
mostra em que etapa (cache, busca, contexto, modelo) uma resposta errada nasceu. A aplicação exportava direto para o
Jaeger: não havia ponto de controle entre o que se captura e o que se guarda.

## Opções consideradas

1. Nunca capturar conteúdo. Atende o DPO e cega o suporte.
2. Capturar sempre e confiar no controle de acesso do Jaeger. É o estado do incidente.
3. Captura decidida pelo ambiente na aplicação e redação no Collector, como última barreira antes do backend.

## Decisão

Opção 3.

**Spans por etapa** (`app/assistant/main.py`, `llm.py`), serviço `vereda-assistant`:

| Span | Atributos |
|---|---|
| `ask` (raiz) | `app.tenant_id`, `app.employee_id`, `app.origin`, `app.sources`, `app.guard.output_blocked`, `app.semantic_similarity` |
| `cache.lookup` → `cache.exact.lookup`, `cache.semantic.lookup` | `app.cache.eligible`, `app.cache.result` (`bypass`, `exact_hit`, `semantic_hit`, `miss`) |
| `embeddings text-embedding-fake` | `gen_ai.operation.name=embeddings`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `hr.employee.lookup` | (só em pergunta pessoal) |
| `retrieval.search` | `app.retrieval.chunks`, `app.retrieval.doc_ids` |
| `chat gpt-fake-large` | GenAI semconv: `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.response.id`, `gen_ai.response.finish_reasons`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
| `cache.store` | (só quando a resposta é cacheável) |

**Captura de conteúdo, numa configuração só: `APP_ENV`** (`compose.yaml`: `APP_ENV: ${APP_ENV:-production}`;
`app/assistant/telemetry.py`):

- `production` (padrão): nenhum conteúdo — nem pergunta, nem mensagens, nem resposta;
- `development`: `gen_ai.input.messages` (system e user, com a data e a hora), `gen_ai.output.messages`,
  `app.question` e `app.answer`, com o CPF e o salário do colaborador mascarados na aplicação (`[REDIGIDO]`): a
  aplicação sabe exatamente quais valores do `hr-fake` são sensíveis.

**Collector** (`otel/collector.yaml`, serviço `otel-collector`): a aplicação exporta OTLP/HTTP só para ele, e só ele
exporta para o Jaeger. Dois processadores `transform`:

- `content_policy`: em qualquer recurso que não declare `deployment.environment.name=development`, remove os
  atributos de conteúdo (`app.question|answer|prompt`, `gen_ai.input.messages|output.messages|...`). Falha fechada:
  sem ambiente declarado, conta como produção;
- `redact_pii`, em qualquer ambiente: remove atributos cujo nome indique CPF ou salário; redige CPF formatado
  (`\d{3}.\d{3}.\d{3}-\d{2}`) e só com dígitos (11 dígitos); redige valor em reais logo depois de "salário/salary".
  Em atributos de span, de evento e de recurso.

A aplicação decide o que capturar; o Collector protege inclusive do que alguém capturar por engano amanhã. O
destino é reversível: trocar ou somar backends é configuração do Collector, sem tocar na instrumentação.

## Consequências

- Em production o suporte vê a cadeia de etapas, a origem, os documentos recuperados, os tokens e o custo, mas não o
  texto. Para investigar o texto, reproduz em development (README, "Como rodar").
- O Collector é mais um serviço a operar; se ele cair, os traces se perdem (o SDK descarta após o buffer), mas a
  aplicação continua respondendo.
- Residual: salário escrito sem o rótulo "salário" e fora dos valores conhecidos do colaborador passaria pelo
  Collector em development; `app.employee_id` (identificador interno, pseudônimo) continua no trace para correlação.

## Evidência

Itens da suíte: `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-captura-de-conteudo-por-ambiente` (production: nenhum
atributo de conteúdo nem o texto das perguntas; development: o span do modelo com `TASK: answer` e
`Data e hora atual`), `inc06-spans-por-etapa`, `inc06-collector-redige-span-sintetico` (um span com CPF e salário
enviado direto ao Collector chega ao Jaeger como `CPF: [CPF REDIGIDO]` e `Salário: [SALÁRIO REDIGIDO]`).

```bash
docker compose config | grep -A3 "OTEL_EXPORTER"      # http://otel-collector:4318
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0
```
