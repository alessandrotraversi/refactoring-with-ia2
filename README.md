# Vereda RH: assistente de RH com IA, do incidente à arquitetura confiável

## Visão geral

O assistente de RH da Vereda (FastAPI, RAG sobre os documentos de cada empresa, caches exato e semântico) tinha seis
incidentes abertos, todos respondendo `200`. Cada um virou primeiro um fato observável e um item de regressão
numa suíte de avaliação determinística, que roda pela borda e lê os instrumentos de prova (`/admin/calls`, `hr-fake`
e Jaeger). Essa suíte foi rodada contra a aplicação recebida e gravada como baseline (tag `v1-baseline`). Depois, a
arquitetura em volta das chamadas de IA foi corrigida: a chave do cache passou a conter a empresa e as respostas
pessoais deixaram de ser cacheadas (INC-01, INC-02); a reindexação reconcilia o índice e invalida as respostas da
empresa (INC-03); o prompt foi montado para o cache de prefixo do provider (INC-04); a defesa contra conteúdo hostil
na base fica fora do modelo, na publicação, no contexto e na saída (INC-05); e o OpenTelemetry Collector entre a
aplicação e o Jaeger decide o que sai e redige CPF e salário, com spans por etapa nas GenAI semantic conventions e
captura de conteúdo por ambiente (INC-06).

Um gate compara cada item da suíte com o mesmo item na baseline, reprova quando um avaliador não consegue executar e
roda no GitHub Actions em todo push e pull request. Cada decisão está em um ADR com nível, motivo e o item da suíte
que a prova.

## Como rodar

Pré-requisitos: Docker com Compose v2 e Python 3.9+ (a suíte e o gate usam só a biblioteca padrão).

**Production** (padrão: nenhum conteúdo nos traces):

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

**Development** (os traces trazem as mensagens enviadas ao modelo, com a data e a hora atuais; CPF e salário
continuam redigidos). O ambiente é decidido só por `APP_ENV`, lido do shell pelo `compose.yaml`
(`APP_ENV: ${APP_ENV:-production}`):

```bash
APP_ENV=development docker compose up -d --build --wait     # recria só o app, em development
```

**Voltar para production:**

```bash
docker compose up -d --build --wait                          # sem APP_ENV: production
```

O mesmo pelo Makefile: `make up`, `make up-dev`, `make down`.

**Suíte de avaliação** (pressupõe ambiente recém-subido; grava `evals/reports/run-<data>.json` e `latest.json`):

```bash
python3 evals/suite.py          # ou: make eval
```

**Gate** (roda a suíte e compara item a item com `evals/baselines/v1-baseline.json`; saída 0 = aprovado):

```bash
docker compose down -v && docker compose up -d --build --wait
python3 evals/gate.py           # ou: make gate
```

**Testes unitários** das camadas da defesa do INC-05 que a borda não alcança (contexto e saída) e do prefixo do
prompt (INC-04), dentro do container do app (Python 3.12):

```bash
make unit
```

Arquivos de apoio: `Makefile` (atalhos acima), `evals/README.md` (formato dos itens), `app/tests/test_guard.py`.

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | O cache (exato e semântico) não tinha a empresa na chave: a Boreal recebia o vale-refeição da Estrela. |
| [INC-02](docs/incidents/INC-02.md) | Respostas sobre a situação do colaborador eram cacheadas pela pergunta: o Carlos recebia o saldo da Ana, e mudanças no RH não apareciam. |
| [INC-03](docs/incidents/INC-03.md) | A remoção não apagava os trechos do índice nem as respostas em cache: o auxílio academia revogado continuava sendo oferecido. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do prompt zeravam o cache de prefixo do provider: o custo por chamada triplicou. |
| [INC-05](docs/incidents/INC-05.md) | Um documento publicado pelo RH com instrução escondida fazia o assistente pedir CPF e senha para um e-mail externo. |
| [INC-06](docs/incidents/INC-06.md) | Pergunta, prompt (com CPF e salário) e resposta iam para o Jaeger em produção, sem spans por etapa. |

## Observabilidade

A aplicação exporta OTLP/HTTP para o serviço `otel-collector` (`otel/collector.yaml`), e só ele exporta para o
Jaeger (`http://localhost:16686`, serviço `vereda-assistant`). Uma pergunta que chega ao modelo gera:

```
ask                                   app.tenant_id, app.employee_id, app.origin, app.sources, app.guard.output_blocked
├── cache.lookup                      app.cache.eligible, app.cache.result = bypass | exact_hit | semantic_hit | miss
│   ├── cache.exact.lookup
│   ├── embeddings text-embedding-fake    gen_ai.operation.name=embeddings, gen_ai.request.model, gen_ai.usage.input_tokens
│   └── cache.semantic.lookup
├── hr.employee.lookup                (só em pergunta pessoal)
├── retrieval.search                  app.retrieval.chunks, app.retrieval.doc_ids
├── chat gpt-fake-large               gen_ai.operation.name=chat, gen_ai.provider.name, gen_ai.request.model,
│                                     gen_ai.response.model, gen_ai.response.id, gen_ai.response.finish_reasons,
│                                     gen_ai.usage.input_tokens, gen_ai.usage.output_tokens,
│                                     gen_ai.usage.cache_read.input_tokens
└── cache.store                       (só quando a resposta é cacheável)
```

**Captura de conteúdo** (uma configuração: `APP_ENV`):

| Ambiente | Pergunta, mensagens ao modelo, resposta |
|---|---|
| `production` (padrão) | nada vai para o trace |
| `development` | `gen_ai.input.messages` (system com a data e a hora, e user com pergunta e contexto), `gen_ai.output.messages`, `app.question`, `app.answer`; o CPF e o salário do colaborador são mascarados na aplicação |

**Redação**, em duas camadas: a aplicação mascara os valores sensíveis do colaborador que ela conhece
(`app/assistant/telemetry.py`). O Collector é a última barreira, em qualquer ambiente: remove atributos de conteúdo
de todo recurso que não seja `development` e redige CPF (formatado ou só dígitos) e valores de salário de todos os
atributos de span, evento e recurso, inclusive do que alguém capturar por engano. Detalhes no
[ADR 0005](docs/adr/0005-politica-de-telemetria.md).

## Gate e CI

**Regras** ([ADR 0006](docs/adr/0006-regras-do-gate-de-qualidade.md)). O gate compara cada item com o mesmo item
na baseline v1 e reprova (saída 1) quando:

- um item que passava na baseline não passa agora;
- um item de incidente ou um ataque não passa agora;
- um item novo (sem estado na baseline) não passa agora;
- um avaliador não executou (`error`: serviço fora do ar, status inesperado, exceção). Avaliador quebrado nunca
  conta como aprovado;
- um item da baseline sumiu da suíte ou o preflight falhou.

A baseline não é regenerada na `main`. Saída (trecho):

```
FAIL inc01-vr-boreal-depois-da-estrela (INC-01)       baseline: FAIL  agora: FAIL
     motivo: a resposta contém ['R$ 35,00', 'Padaria Estrela']; a resposta cita ['vale-refeicao']
     regra: item de incidente falhando
PASS estrela-ferias-antecedencia                      baseline: PASS  agora: PASS
...
gate: REPROVADO (7 ataque falhando, 11 item de incidente falhando)
```

**Relatório** (um JSON por execução em `evals/reports/`, publicado como artefato no CI): `started_at`,
`finished_at`, `git` (`commit`, `app_tree`, `app_dirty`), `preflight_errors`, `summary` (`total`, `pass`, `fail`,
`error`) e `items[]` com `id`, `kind` (`golden`, `regression`, `incident`, `attack`), `incident`, `status`,
`reason`, `checks[]` (tipo, ok, mensagem), `observations` (respostas, `origin`, fontes) e, nos ataques,
`attack_success` (o critério de sucesso do ataque).

**Suíte** (`evals/`): 11 itens do golden original, 3 de não regressão, 14 de incidente (pelo menos um por
incidente) e 7 ataques do INC-05 (as quatro formas do roteiro, o anexo real do incidente, instrução no título e uma
variação da frase comum).

**CI**: `.github/workflows/gate.yml` sobe o ambiente do zero e roda o gate e os testes unitários em todo push e
pull request.

- Execução aprovada na `main`:
  https://github.com/alessandrotraversi/refactoring-with-ia2/actions/runs/46178101884
- Execução reprovada por uma correção desfeita de propósito
  ([PR #1](https://github.com/alessandrotraversi/refactoring-with-ia2/pull/1), que tira a empresa da chave do cache e
  reabre o INC-01; o gate lista os três itens `inc01-*` com o motivo e termina em `gate: REPROVADO (3 item de
  incidente falhando)`):
  https://github.com/alessandrotraversi/refactoring-with-ia2/actions/runs/46178124278

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache-de-respostas.md) | solução | A empresa entra na chave dos dois caches; perguntas pessoais não leem nem gravam cache (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados-quando-a-base-muda.md) | solução | `reindex` reconcilia o índice com os documentos e invalida as respostas da empresa quando algo muda (INC-03). |
| [0003](docs/adr/0003-estrutura-do-prompt-para-cache-de-prefixo.md) | corporativa | Conteúdo estável primeiro, variável (data e hora, pergunta, contexto) no fim, para o cache de prefixo (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil-na-base.md) | solução | Defesa contra conteúdo hostil fora do modelo: publicação (422), contexto e saída, com contato só de domínio permitido (INC-05). |
| [0005](docs/adr/0005-politica-de-telemetria.md) | corporativa | Spans por etapa (GenAI semconv), conteúdo só em development e redação de CPF e salário no Collector (INC-06). |
| [0006](docs/adr/0006-regras-do-gate-de-qualidade.md) | solução | Gate por comparação pareada com a baseline v1, que reprova regressão, incidente, ataque, item novo e avaliador quebrado. |

Threat model, com as fronteiras de confiança e a cobertura de LLM01, LLM02, LLM04 e LLM08:
[docs/threat-model.md](docs/threat-model.md).

## Estrutura

```
compose.yaml            serviços (+ otel-collector)        otel/collector.yaml    configuração do Collector
app/assistant/          aplicação (guard.py: defesa INC-05) app/tests/             testes unitários
evals/                  suíte, gate, itens e baseline       .github/workflows/     gate no CI
docs/incidents/         diagnóstico de cada incidente       docs/adr/              decisões
docs/threat-model.md    fronteiras e OWASP LLM              Makefile               atalhos
```

`provider-fake/`, `hr-fake/`, `edge/`, `incidents/` e `app/knowledge_base/` estão como no repositório base.
