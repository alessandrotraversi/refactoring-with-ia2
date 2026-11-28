# INC-04: o custo com IA mais que triplicou, sem nenhum erro

Relato: [incidents/INC-04-custo-sem-erro.md](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=4"
```

## Observado

```json
[{"model":"gpt-fake-large","task":"answer","input_tokens":1643,"cached_tokens":0,"output_tokens":41,"cost_usd":0.0045175,"duration_ms":1369},
 {"model":"text-embedding-fake","task":"embed", ...},
 {"model":"gpt-fake-large","task":"answer","input_tokens":1657,"cached_tokens":0,"output_tokens":35,"cost_usd":0.0044925,"duration_ms":1319},
 {"model":"text-embedding-fake","task":"embed", ...}]
```

Duas chamadas seguidas, com ~1.450 tokens de instruções idênticas, e `cached_tokens: 0` nas duas. O provider cobra o
prefixo em cache a 10% do preço a partir de 1.024 tokens em comum; aqui nada é aproveitado. O relato bate com a data:
o custo sobe a partir de 12/08, e o `app/CHANGELOG.md` registra nesse dia: "O assistente passa a receber a data e a
hora atuais **no início** das instruções do modelo".

## Causa

`app/assistant/prompt.py:66-68`, o primeiro conteúdo da entrada é a data e a hora com microssegundos, diferente a
cada chamada:

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O cache de prompt é por match de prefixo: o primeiro caractere diferente (`<|system|>\nData e hora atual: 2026-...`)
zera o aproveitamento de tudo o que vem depois, inclusive das ~1.450 tokens do manual, que são idênticos.

## Correção

[ADR 0003: estrutura do prompt para o cache de prefixo do provider](../adr/0003-estrutura-do-prompt-para-cache-de-prefixo.md):
conteúdo estável primeiro (manual), conteúdo variável no fim (data e hora, pergunta, contexto). A data e a hora
continuam em toda chamada.

## Itens da suíte

- `inc04-prefixo-no-cache-do-provider` (segunda chamada `answer` com `cached_tokens >= 1024`)
- a data e a hora no prompt são conferidas em development por `inc06-captura-de-conteudo-por-ambiente`
