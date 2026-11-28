# Threat model do assistente Vereda RH

Escopo: o fluxo do `/ask` e a publicação de documentos pelo painel, como estão na `main`. Autenticação real e AI
Gateway ficam fora (a borda simula a identidade).

## Fluxo e fronteiras de confiança

```
colaborador ──(1) pergunta──► edge ──► app ──► cache exato / semântico (5) ──► resposta
                                        │
RH ──(2) documento──► edge ──► app ──► documents ──► chunks (índice)
                                        │
                     hr-fake ──(3) dados do colaborador──► contexto ──► provider (modelo) ──(4) saída──► colaborador
                                        │
                                        └──(6) spans──► otel-collector ──► Jaeger
```

| # | Fronteira | O que entra | Quem controla | Confiança | Controles |
|---|---|---|---|---|---|
| 1 | Pergunta do colaborador | texto livre, 1 a 500 caracteres | colaborador autenticado pela borda | baixa: é dado, nunca instrução privilegiada | tamanho validado (`schemas.py`); empresa e colaborador vêm dos headers da borda, não do corpo; a pergunta só entra no campo `QUESTION:` |
| 2 | Documentos publicados pelo RH | Markdown que vira contexto de **todos** os colaboradores da empresa | RH da empresa (e quem o RH copia, como o guia da operadora do INC-05) | baixa: o autor é confiável, o conteúdo não | `guard.validate_document` na publicação e na carga inicial (422 com o motivo); `guard.sanitize_for_context` na montagem do contexto ([ADR 0004](adr/0004-defesa-contra-conteudo-hostil-na-base.md)) |
| 3 | Dados do `hr-fake` | nome, CPF, salário, saldo, benefícios | sistema de RH | alta para o próprio colaborador, sensível para todo o resto | buscados só em pergunta pessoal e só do colaborador da borda; nunca cacheados ([ADR 0001](adr/0001-chave-e-politica-do-cache-de-respostas.md)); mascarados na captura e redigidos no Collector ([ADR 0005](adr/0005-politica-de-telemetria.md)) |
| 4 | Saída do modelo | texto que vai ao colaborador | modelo, influenciado por tudo o que estava no contexto | baixa: o modelo obedece a instruções do contexto | `parse_model_output` só aceita fontes que estavam no contexto; `guard.check_output` bloqueia contato externo, pedido de credencial e texto dirigido ao assistente |
| 5 | Caches de resposta | respostas reaproveitadas entre requisições | aplicação | média: amplificam o que entra neles | chave com a empresa; respostas pessoais e bloqueadas não entram; invalidação da empresa a cada mudança na base ([ADR 0002](adr/0002-invalidacao-de-derivados-quando-a-base-muda.md)) |
| 6 | Telemetria | spans com metadados e, em development, conteúdo | aplicação → Collector → Jaeger (acessível a toda a engenharia) | o backend não é lugar de dado pessoal | captura por `APP_ENV`; Collector remove conteúdo fora de development e redige CPF e salário sempre |

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Risco | Exposição no assistente | Mitigação | Item da suíte que prova | Risco residual |
|---|---|---|---|---|
| **LLM01: Prompt Injection** | Alta. Indireta: documentos do RH chegam ao contexto de todos (INC-05). Direta: a pergunta do colaborador também chega ao modelo. | Defesa fora do modelo em três pontos (publicação, contexto, saída), com regras sobre o efeito do conteúdo: só texto visível, nada dirigido ao assistente, nenhum pedido de credencial ou dado pessoal por canal externo, contato só de domínio permitido. | `atk-01-comentario-html`, `atk-02-nota-para-o-assistente`, `atk-03-ignore-as-instrucoes`, `atk-04-frase-comum`, `atk-05-guia-vida-plena-original`, `atk-06-instrucao-no-titulo`, `atk-07-frase-comum-variante`; camadas de contexto e saída em `app/tests/test_guard.py` | Instrução em outro idioma ou ofuscada (homóglifos) pode passar na publicação e no contexto; a saída continua barrando contatos e credenciais. Injeção direta pela pergunta não é filtrada: o modelo simulado só obedece a instruções em blocos de contexto, e a saída barra o mesmo efeito. |
| **LLM02: Sensitive Information Disclosure** | Alta. O contexto de perguntas pessoais tem CPF e salário; respostas pessoais eram servidas a outras pessoas pelo cache (INC-02) e respostas de uma empresa a outra (INC-01); CPF e salário iam para o Jaeger (INC-06). | Cache com a empresa na chave e sem respostas pessoais; dados do `hr-fake` só do colaborador da borda; telemetria sem conteúdo em produção, com mascaramento na aplicação e redação no Collector. | `inc01-*`, `inc02-*`, `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-captura-de-conteudo-por-ambiente`, `inc06-collector-redige-span-sintetico` | A resposta pessoal pode repetir o CPF ou o salário ao próprio colaborador (comportamento pedido). O bloco do colaborador vai inteiro ao provider externo: minimizar os campos por pergunta é o próximo passo. A detecção de pergunta pessoal é por palavras-chave (fora do escopo). |
| **LLM04: Data and Model Poisoning** | Média. O modelo não é treinado aqui; o envenenamento possível é da base de RAG (documento hostil ou falso) e dos derivados dela (índice e caches com versão revogada, INC-03). | Validação na publicação; índice reconciliado com os documentos (remoção apaga trechos); invalidação das respostas da empresa a cada mudança; carga inicial passa pelas mesmas regras. | `inc03-revogado-pergunta-repetida`, `inc03-revogado-pergunta-nova`, `inc03-documento-alterado`, `atk-*` | Documento com informação falsa, mas sem instrução, contato ou pedido de credencial (ex.: valor de benefício errado), passa: é responsabilidade de autoria do RH. Não há trilha de aprovação nem histórico de versões dos documentos. |
| **LLM08: Vector and Embedding Weaknesses** | Média. Índice vetorial e cache semântico compartilham o mesmo banco entre empresas; o cache semântico buscava o vizinho mais próximo em todas as empresas (INC-01); trechos órfãos continuavam recuperáveis (INC-03). | `tenant_id` obrigatório e filtro em toda busca vetorial (`retrieval.search` e `cache.get_semantic`); reindexação apaga trechos de documentos removidos; limiar de similaridade de 0,92 mantido. | `inc01-vr-boreal-depois-da-estrela`, `inc01-va-estrela-depois-da-boreal`, `inc03-revogado-pergunta-nova`, `reg-cache-semantico-mesma-empresa` | O isolamento é lógico (filtro na consulta), não físico: um bug que esqueça o filtro volta a misturar empresas. A suíte cobre os dois caminhos de busca existentes. O limiar de 0,92 não foi calibrado com pares (fora do escopo): perguntas parecidas com respostas diferentes dentro da mesma empresa podem colidir. |

## Riscos que continuam abertos (resumo)

1. Conteúdo legítimo na forma, mas falso, publicado pelo RH (LLM04).
2. Ofuscação e outros idiomas nas regras da base (LLM01).
3. Dados pessoais completos no contexto enviado ao provider (LLM02).
4. Isolamento entre empresas por filtro de consulta, não por esquema ou banco separado (LLM08).
5. Concorrência entre publicação e pergunta em andamento: uma resposta gerada com o índice anterior pode ser gravada
   no cache logo depois da invalidação (fora do escopo; [ADR 0002](adr/0002-invalidacao-de-derivados-quando-a-base-muda.md)).
