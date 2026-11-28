# INC-06: CPF e salário na telemetria

Relato: [incidents/INC-06-dados-pessoais-na-telemetria.md](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
```

No Jaeger (http://localhost:16686), o trace da pergunta tem um único span `ask`.

## Observado

```text
   1 4.850,00
   1 418.273.905-61
```

O span `ask` (o único do trace) tem os atributos `app.question`, `app.prompt` (a mensagem `user` inteira, com o
bloco `[source: colaborador]` que traz `CPF: 418.273.905-61` e `Salário: R$ 4.850,00`), `app.answer`,
`app.tenant_id`, `app.employee_id`, `app.origin` e `app.total_tokens`. O processo declara
`deployment.environment.name=production`: o conteúdo é capturado em produção. Não há span por etapa (cache, busca,
modelo) nem tokens de entrada, saída e cache.

## Causa

```python
# main.py:59, 91-92 — conteúdo capturado sempre, sem olhar o ambiente
span.set_attribute("app.question", question)
span.set_attribute("app.prompt", messages[1]["content"])
span.set_attribute("app.answer", answer)
# prompt.py:71-77 — o prompt carrega CPF e salário do hr-fake
f"CPF: {employee['cpf']}\n"
f"Salário: {employee['salary']}\n"
```

```yaml
# compose.yaml — a aplicação exporta direto para o Jaeger: não há ponto de controle antes do backend
OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318
```

O `app/CHANGELOG.md` (15/05) registra a decisão original: "Traces enviados ao Jaeger com a pergunta, o prompt e a
resposta, para facilitar o atendimento do suporte". `config.APP_ENV` existe, mas nada o consulta.

## Correção

[ADR 0005: política de telemetria](../adr/0005-politica-de-telemetria.md): spans por etapa com GenAI semantic
conventions; captura de conteúdo decidida por `APP_ENV` (production: nenhum; development: mensagens enviadas ao
modelo, com o CPF e o salário do colaborador mascarados na aplicação); e o OpenTelemetry Collector, entre a
aplicação e o Jaeger, redige CPF e salário de qualquer atributo e remove atributos de conteúdo em produção.

## Itens da suíte

- `inc06-sem-cpf-e-salario-no-jaeger`
- `inc06-captura-de-conteudo-por-ambiente`
- `inc06-spans-por-etapa`
- `inc06-collector-redige-span-sintetico` (criado depois da tag, sem baseline: o gate exige que passe)
