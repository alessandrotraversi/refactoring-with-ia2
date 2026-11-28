# 0003. Montar o prompt com o conteúdo estável primeiro e o variável no fim

- Status: aceita
- Data: 2026-11-28
- Nível: corporativa
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

O custo por dia subiu de US$ 1,59 para US$ 5,43 em 12/08 com o mesmo volume de chamadas, sem erro nenhum. O
`app/CHANGELOG.md` registra nesse dia a data e a hora atuais "no início das instruções do modelo". O cache de prompt
do provider é por match de prefixo (a partir de 1.024 tokens em comum, entrada lida do cache a 10% do preço): com
um timestamp com microssegundos no primeiro caractere, nenhuma chamada compartilha prefixo e o manual de ~1.450
tokens, idêntico em toda chamada, é cobrado inteiro toda vez (`cached_tokens: 0`).

Restrição: a feature de 12/08 continua — o modelo recebe a data e a hora atuais em toda chamada.

## Opções consideradas

1. Tirar a data do prompt. Quebra a feature.
2. Arredondar a data para o dia ou a hora. Diminui o problema, não o resolve (a virada de hora zera o cache) e
   muda o que o produto pediu.
3. Reordenar: o conteúdo estável abre a entrada e o variável a fecha.

## Decisão

Opção 3, em `app/assistant/prompt.py`. A ordem da entrada passa a ser: manual (estável) → `Data e hora atual: ...`
(fim do system prompt) → mensagem do usuário (pergunta, empresa e contexto, variáveis). A data e a hora continuam em
toda chamada, agora com precisão de segundos.

Regra que vale para qualquer sistema que use um provider com cache de prefixo (por isso o nível corporativo):
**nada que varia por chamada antes do último bloco estável**. Data, identificadores, pergunta e contexto recuperado
vão depois das instruções fixas.

## Consequências

Medido no provider-fake, duas perguntas seguidas da Daniela:

| | input_tokens | cached_tokens | custo (US$) | duração |
|---|---|---|---|---|
| antes (v1) | 1.643 | 0 | 0,0045175 | 1.369 ms |
| depois | 1.641 | 1.408 | 0,0013445 | 806 ms |

−70% de custo por chamada e −40% de latência, a proporção inversa da subida de agosto. O aproveitamento depende de
haver uma chamada ao mesmo modelo nos últimos 5 minutos; em volume normal (~1.200 chamadas por dia, em horário
comercial) isso é a regra. Mudar o manual invalida o prefixo uma vez. Qualquer conteúdo variável que alguém acrescente
no começo do system prompt reabre o incidente em silêncio: por isso existe o item da suíte e o teste unitário.

## Evidência

- Item da suíte: `inc04-prefixo-no-cache-do-provider` (a chamada `answer` mais recente tem `cached_tokens >= 1024`).
- Teste unitário: `app/tests/test_guard.py::PromptPrefixTest` (o system prompt começa pelo manual e contém a data).
- Data e hora no prompt, conferidas no trace em development: `inc06-captura-de-conteudo-por-ambiente`.

```bash
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"   # a chamada answer mais recente com "cached_tokens":1408
```
