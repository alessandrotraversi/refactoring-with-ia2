# 0001. Incluir a empresa na chave do cache e não cachear respostas pessoais

- Status: aceita
- Data: 2026-11-28
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

O cache exato (`answer_cache`) e o semântico (`semantic_cache`) eram indexados só pela pergunta. Mas a resposta
depende de mais coisas:

- da **empresa**: o contexto vem dos documentos dela (vale-refeição de R$ 35,00 na Estrela; na Boreal, não há
  vale-refeição). INC-01: o Bruno (Boreal) recebeu do cache semântico a resposta gerada para a Ana (Estrela);
- da **pessoa**, quando a pergunta é sobre a situação do próprio colaborador: o contexto inclui o bloco do `hr-fake`
  (saldo, benefícios, CPF, salário). INC-02: o Carlos recebeu os 18 dias da Ana do cache exato, e uma alteração no
  `hr-fake` não aparecia porque a resposta tinha ficado congelada.

Restrição: os dois caches continuam existindo e servindo o que pode ser reaproveitado (desligar o cache devolve o
custo do INC-04).

## Opções consideradas

1. Desligar os caches. Resolve os dois incidentes e devolve todo o custo e a latência.
2. Chave por empresa e por colaborador em todas as perguntas. Isola, mas a resposta pessoal continua desatualizada
   quando o `hr-fake` muda (precisaria de TTL ou de evento de mudança do RH, que não existe) e a taxa de acerto das
   perguntas de política cai sem motivo: a política é a mesma para toda a empresa.
3. Chave por empresa para perguntas de política; perguntas pessoais não são cacheadas.

## Decisão

Opção 3. A regra é: **a chave contém tudo de que a resposta depende, e só é cacheável a resposta que depende apenas
de dados que o próprio sistema sabe invalidar**.

- Cache exato: `sha256(tenant_id + "\n" + pergunta normalizada)`, com coluna `tenant_id` (`app/assistant/cache.py`).
- Cache semântico: coluna `tenant_id` e filtro `WHERE tenant_id = %s` na busca do vizinho mais próximo.
- Pergunta pessoal (colaborador identificado e `hr.is_personal`): não lê nem grava nenhum dos caches; a resposta é
  sempre gerada com os dados atuais do `hr-fake`. A gravação também exige que nenhum dado do colaborador tenha
  entrado no contexto (`employee is None`). O span `cache.lookup` registra a decisão (`app.cache.result`:
  `bypass`, `exact_hit`, `semantic_hit` ou `miss`).
- A invalidação quando a base muda é a [ADR 0002](0002-invalidacao-de-derivados-quando-a-base-muda.md).

## Consequências

- Uma resposta de uma empresa nunca é servida a outra, por nenhum dos caches.
- Toda pergunta pessoal chama o modelo. É o custo da correção: hoje são perguntas curtas e o prefixo do prompt é
  aproveitado ([ADR 0003](0003-estrutura-do-prompt-para-cache-de-prefixo.md)), então cada uma sai a ~30% do preço cheio.
- A detecção de pergunta pessoal continua sendo a heurística por palavras-chave recebida (fora do escopo). Se ela
  errar para "não pessoal", o contexto não recebe dados do colaborador e a resposta vem dos documentos, que é
  reaproveitável na empresa — o erro não vaza dado de uma pessoa para outra.
- Uma nova dimensão de que a resposta passe a depender (idioma, cargo, unidade) precisa entrar na chave.

## Evidência

Itens da suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-vr-boreal-mesma-frase`,
`inc01-va-estrela-depois-da-boreal`, `inc02-saldo-de-cada-um`, `inc02-saldo-atualizado-no-hr`,
`inc02-beneficios-de-outra-pessoa`. Não regressão (o cache continua servindo): `reg-cache-exato-mesma-empresa`,
`reg-cache-semantico-mesma-empresa`.

```bash
ask tok-ana    "Qual o valor do vale-refeição?"    # origin model, R$ 35,00
ask tok-bruno  "qual é o valor do vale-refeição?"  # origin model, "A Metalúrgica Boreal não oferece vale-refeição." (vale-alimentacao)
ask tok-carlos "Qual o valor do vale-refeição?"    # origin exact_cache, R$ 35,00, nenhuma chamada answer nova em /admin/calls
ask tok-carlos "Quantos dias de férias eu tenho?"  # 7 dias; depois do PATCH vacation_days=5, 5 dias (origin model)
```
