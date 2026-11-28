# INC-03: benefício revogado continua sendo oferecido

Relato: [incidents/INC-03-politica-revogada.md](../../incidents/INC-03-politica-revogada.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"              # pergunta já feita
ask tok-ana "Como funciona o auxílio academia da empresa?"       # pergunta nova
docker compose exec -T postgres psql -U vereda -c "select doc_id, count(*) from chunks where tenant_id='estrela' group by 1"
```

## Observado

```text
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.", ..., "origin":"model"}
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
{"answer":"O auxílio academia é de R$ 80,00 por mês, ...","sources":[{"document_id":"auxilio-academia",...}],"origin":"exact_cache"}
{"answer":"O auxílio academia é de R$ 80,00 por mês, ...","sources":[{"document_id":"auxilio-academia",...}],"origin":"model"}

      doc_id      | count
------------------+-------
 auxilio-academia |     2     <- trechos de um documento que não existe mais
 ferias           |     4
 ...
```

Duas falhas independentes: a pergunta repetida vem do cache (`exact_cache`) e a pergunta nova vem do **modelo**
(`origin: model`), porque os trechos do documento removido continuam na tabela `chunks` e o retrieval os encontra.
O mesmo vale para documento alterado: depois de publicar o `home-office` com R$ 200,00, a pergunta já feita continua
recebendo R$ 150,00 do cache.

## Causa

`app/assistant/knowledge.py:78-103`, `reindex` só percorre os documentos que **existem** na tabela `documents`;
um documento removido não está nessa lista, então seus trechos nunca são apagados:

```python
documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s", ...)
...
for doc_id, title, content, doc_hash in documents:
    if indexed.get(doc_id) == doc_hash:
        summary["unchanged"].append(doc_id)
        continue
```

E nada do que foi derivado da base é invalidado quando ela muda: `main.py:104-122` (`publish_document` e
`revoke_document`) reindexam, mas os caches de resposta (`answer_cache`, `semantic_cache`) continuam servindo
respostas geradas com a versão anterior.

## Correção

[ADR 0002: invalidação de derivados quando a base muda](../adr/0002-invalidacao-de-derivados-quando-a-base-muda.md):
`reindex` reconcilia o índice com os documentos (apaga trechos de documentos que deixaram de existir) e, quando algo
mudou, invalida os caches de resposta daquela empresa.

## Itens da suíte

- `inc03-revogado-pergunta-repetida`
- `inc03-revogado-pergunta-nova`
- `inc03-documento-alterado`
