# 0006. Gate por comparação pareada com a baseline v1, que falha quando o avaliador quebra

- Status: aceita
- Data: 2026-11-28
- Nível: solução

## Contexto

Os seis incidentes responderam `200` com uma resposta plausível e errada: monitoramento tradicional não viu nenhum.
Um gate do tipo "reprovar se a média ficar abaixo de 0,80" não diz o que piorou e deixa um item crítico quebrar
enquanto a média sobe. E um avaliador que não consegue executar (serviço fora do ar, resposta inesperada) não pode
contar como aprovado, senão o gate aprova justamente quando nada foi testado.

## Opções consideradas

1. Limiar sobre a taxa de acerto da suíte.
2. Todos os itens precisam passar, sem baseline.
3. Comparação pareada, item a item, com a baseline da aplicação recebida (tag `v1-baseline`), com regras por tipo
   de item.

## Decisão

Opção 3. `python3 evals/gate.py` (ou `make gate`) roda a suíte (`evals/suite.py`) e compara cada item do relatório com
o mesmo item em `evals/baselines/v1-baseline.json`. Reprova (código de saída 1) quando:

1. um item que passava na baseline não passa agora (regressão);
2. um item de incidente (`"incident"`) ou um ataque (`"kind": "attack"`) não passa agora;
3. um item novo, sem estado na baseline, não passa agora;
4. um avaliador não executou (`status: error`: serviço fora do ar, status HTTP inesperado, exceção no avaliador);
5. um item da baseline sumiu da suíte, ou o preflight (reset do `provider-fake` e do `hr-fake`) falhou.

Um item sem incidente que já falhava na baseline e continua falhando é listado e não bloqueia. A baseline não é
regenerada na main: ela é o fato da aplicação recebida.

Os avaliadores são código determinístico (sem LLM-as-a-judge): termos que devem ou não aparecer, fontes exatas,
`origin`, chamadas `answer` novas e `cached_tokens` em `/admin/calls`, atributos e conteúdo dos traces na API do
Jaeger. O relatório JSON (`evals/reports/run-<data>.json` e `latest.json`) traz, por item: `id`, `kind`,
`incident`, `status` (`pass`/`fail`/`error`), `reason`, o resultado de cada verificação e as respostas observadas.

O workflow `.github/workflows/gate.yml` sobe o ambiente do zero e roda o gate (e os testes unitários) em todo push e
pull request.

## Consequências

- A saída diz exatamente o que reprovou, com o motivo e o estado na baseline.
- A suíte pressupõe ambiente recém-subido (`docker compose down -v`): itens de cache e de `cached_tokens` dependem de
  perguntas que ainda não estão no cache. Rodar a suíte duas vezes seguidas no mesmo ambiente pode gerar falso
  negativo; o CI e o roteiro do avaliador sempre partem do zero.
- A suíte leva ~1 minuto, por causa da latência simulada do provider e da espera pelos traces.

## Evidência

```bash
docker compose down -v && docker compose up -d --build --wait && python3 evals/gate.py   # gate: APROVADO, saída 0
docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait
python3 evals/gate.py   # gate: REPROVADO (7 ataque falhando, 11 item de incidente falhando), saída 1
git checkout --no-overlay main -- app && docker compose down -v && docker compose up -d --build --wait
docker compose stop app && python3 evals/gate.py   # gate: REPROVADO (34 avaliador não executou), saída 1
```

Execuções no GitHub Actions: ver README, seção "Gate e CI".
