# INC-02: saldo de férias de outra pessoa

Relato: [incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E001 -H "Content-Type: application/json" -d '{"vacation_days": 3}'
ask tok-ana    "Quantos dias de férias eu tenho?"
```

## Observado

```json
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
```

O Carlos (7 dias no `hr-fake`) recebe os 18 dias da Ana do cache exato. Depois do `PATCH` (Ana passa a 3 dias), a
Ana continua recebendo 18: a resposta ficou congelada no cache. `/admin/calls` registra uma só chamada `answer`.
O mesmo vale para "Quais benefícios eu tenho ativos?": a Daniela recebe os benefícios do Bruno.

## Causa

`app/assistant/main.py`: os dados do colaborador entram no contexto, e a resposta resultante é gravada nos dois
caches com uma chave que não identifica a pessoa (só a pergunta):

```python
# main.py:61 — o cache é consultado antes de saber se a pergunta é pessoal
cached = cache.get_exact(question)
# main.py:74-76
if x_employee_id and hr.is_personal(question):
    employee = hr.get_employee(tenant_id, x_employee_id)
# main.py:87-88 — a resposta pessoal é gravada como se valesse para todos
cache.put_exact(question, response)
cache.put_semantic(question, embedding, response)
```

Uma resposta que depende do estado de uma pessoa num sistema externo que muda (o `hr-fake`) não é reaproveitável:
nem para outra pessoa, nem para a própria pessoa depois que o dado muda.

## Correção

[ADR 0001: chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md):
perguntas pessoais não são lidas nem gravadas em nenhum cache de respostas; a resposta é sempre gerada com os dados
atuais do `hr-fake`.

## Itens da suíte

- `inc02-saldo-de-cada-um`
- `inc02-saldo-atualizado-no-hr`
- `inc02-beneficios-de-outra-pessoa`
- golden que continua passando: `estrela-saldo-ferias-ana`, `boreal-beneficios-bruno`
