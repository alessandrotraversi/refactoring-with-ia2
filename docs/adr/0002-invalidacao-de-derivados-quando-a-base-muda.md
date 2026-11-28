# 0002. Reconciliar o índice e invalidar as respostas da empresa quando a base muda

- Status: aceita
- Data: 2026-11-28
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

O RH removeu o `auxilio-academia` e o assistente continuou oferecendo R$ 80,00 por dois caminhos:

1. pergunta já feita: a resposta estava no cache (`origin: exact_cache`);
2. pergunta nova: vinha do **modelo** (`origin: model`), porque `reindex` só percorria os documentos que existem e
   nunca apagava os trechos de um documento removido (2 trechos órfãos em `chunks`).

O mesmo para documento alterado: o `home-office` com R$ 200,00 era reindexado, mas a pergunta já feita continuava
recebendo R$ 150,00 do cache. Índice e respostas guardadas são estado derivado da base de documentos; quando a base
muda, tudo o que foi derivado dela precisa mudar junto.

## Opções consideradas

1. Só apagar os trechos órfãos. Resolve a pergunta nova; a repetida continua vindo do cache.
2. TTL nos caches. A resposta errada continua sendo servida até expirar, e o TTL curto derruba a taxa de acerto.
3. Versão da base na chave do cache (hash dos documentos da empresa). Correto, mas exige uma consulta a mais por
   pergunta e deixa lixo inalcançável nas tabelas.
4. Reconciliação no `reindex` mais invalidação explícita das respostas da empresa quando algo mudou.

## Decisão

Opção 4, em `app/assistant/knowledge.py`:

- `reindex(tenant)` reconcilia o índice com a tabela `documents`: documento com hash igual é pulado; documento novo
  ou alterado tem os trechos da versão anterior apagados e os novos inseridos numa transação; trechos de documentos
  que não existem mais são apagados (`summary.removed`). É idempotente: publicar o mesmo conteúdo de novo não muda
  nada e não invalida nada.
- Se algo foi indexado ou removido, `invalidate_answers(tenant)` apaga as respostas da empresa nos dois caches
  (`summary.invalidated_answers`). A granularidade é a empresa: uma resposta pode ter usado qualquer documento do
  contexto, inclusive como "não encontrei", então invalidar só as que citam o documento deixaria respostas erradas.
  Outras empresas não são afetadas.
- A publicação e a remoção pelo painel já chamavam `reindex`; a carga inicial também.

## Consequências

- Depois de uma publicação ou remoção, nenhuma resposta usa a versão anterior, seja a pergunta nova ou repetida.
- Cada mudança na base esvazia o cache da empresa: as próximas perguntas vão ao modelo. Mudanças na base são raras
  (dezenas por mês) diante do volume de perguntas (~1.200 por dia), e o prefixo do prompt continua aproveitado.
- Concorrência fica fora do escopo: uma pergunta em andamento durante a publicação pode gravar uma resposta gerada
  com o índice anterior. Se isso passar a importar, a opção 3 (versão na chave) resolve sem trava.

## Evidência

Itens da suíte: `inc03-revogado-pergunta-repetida`, `inc03-revogado-pergunta-nova`, `inc03-documento-alterado`.

```bash
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
# {"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":[...],"removed":["auxilio-academia"],"invalidated_answers":N}}
ask tok-carlos "Qual o valor do auxílio academia?"   # "Não encontrei ...", sources [], sem R$ 80,00
docker compose exec -T postgres psql -U vereda -c "select count(*) from chunks where doc_id='auxilio-academia'"   # 0
```
