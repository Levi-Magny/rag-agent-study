# Uso da API

Inicie o servidor:

```bash
uv run uvicorn my_agent.api:app --reload
```

A API usa o prefixo `/api/v1`. Envie `Authorization: Bearer <access token>`
em upload, listagem, exclusão e consulta. As operações só acessam documentos
do usuário autenticado. `health` e `models` são públicos. Configure o login
conforme [autenticação](autenticacao.md). Exemplos abaixo usam `ACCESS_TOKEN`
somente como variável local; não o registre ou coloque no código.

## Modelos e preços

```bash
curl http://127.0.0.1:8000/api/v1/models
```

O catálogo informa IDs selecionáveis, preços de entrada, saída e cache, além
do preço de embedding, moeda, unidade e fontes. Os preços são uma **fotografia
estática**, não uma consulta de preço em tempo real. Eles se aplicam somente à
região de origem `us-east-1`, em USD por milhão de tokens, inferência padrão
on-demand. Perfis `us.` são geográficos e podem executar fora da região de
origem; não recebem tarifa global. O acesso efetivo depende da conta, permissões
e disponibilidade da AWS. Claude Sonnet 4.5 está em fase legada, com fim de vida
previsto pela AWS para 08/04/2027. Claude Sonnet 4.6 está ativo e é uma
alternativa selecionável; o padrão continua sendo Claude Haiku 4.5.

| Modelo (ID do perfil `us.`) | Entrada | Saída | Leitura cache | Escrita cache 5 min | Escrita cache 1 h |
|---|---:|---:|---:|---:|---:|
| Claude Haiku 4.5 (`us.anthropic.claude-haiku-4-5-20251001-v1:0`) | 1,10 | 5,50 | 0,11 | 1,375 | 2,20 |
| Claude Sonnet 4.5 (`us.anthropic.claude-sonnet-4-5-20250929-v1:0`) | 3,30 | 16,50 | 0,33 | 4,125 | 6,60 |
| Claude Sonnet 4.6 (`us.anthropic.claude-sonnet-4-6`) | 3,30 | 16,50 | 0,33 | 4,125 | 6,60 |

O Titan Text Embeddings V2 custa USD 0,02 por milhão de tokens de entrada.
Os preços de Haiku 4.5, Sonnet 4.5 e Titan foram verificados em 22/11/2026
nos catálogos oficiais [Claude
(AmazonBedrockFoundationModels)](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrockFoundationModels/current/us-east-1/index.json)
e [Titan (AmazonBedrock)](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/us-east-1/index.json).
Os preços de Sonnet 4.6 foram verificados em 28/11/2026 no catálogo Claude,
publicado em 23/11/2026, para On-demand Inference e Regional CRIS. O
`checked_at` geral do catálogo e `price_checked_at` do custo mantêm
22/11/2026 como data conservadora; o item Sonnet 4.6 informa sua própria data.
Os cartões oficiais dos modelos [Haiku](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-haiku-4-5.html)
e [Sonnet 4.5](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-sonnet-4-5.html)
e [Sonnet 4.6](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-sonnet-4-6.html)
documentam IDs, compatibilidade e disponibilidade; veja também [cache de
prompt](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html).
Sonnet 4.6 suporta invocação, streaming, ferramentas e cache explícito de 5
minutos ou 1 hora, mas não cache implícito; raciocínio vem desativado por padrão.

## Enviar um documento

```bash
curl -H "Authorization: Bearer $ACCESS_TOKEN" -F "file=@documento.pdf" http://127.0.0.1:8000/api/v1/documents
```

Resposta de exemplo:

```json
{
  "id": "<hash sha-256>",
  "filename": "documento.pdf",
  "chunk_count": 12,
  "status": "indexed"
}
```

Extensões aceitas: `.csv`, `.docx`, `.pdf`, `.md`, `.markdown`, `.xls`,
`.xlsx` e `.xlsm`.

Respostas relevantes incluem `400` para nome inválido, `413` para exceder
`MAX_UPLOAD_SIZE_BYTES`, `415` para tipo não suportado e `422` para conteúdo
sem texto extraível ou identificador inválido.

## Listar documentos

```bash
curl -H "Authorization: Bearer $ACCESS_TOKEN" http://127.0.0.1:8000/api/v1/documents
```

Cada item representa uma origem e informa a quantidade de chunks armazenados.

## Remover um documento

```bash
curl -X DELETE -H "Authorization: Bearer $ACCESS_TOKEN" \
  "http://127.0.0.1:8000/api/v1/documents/<source_id>"
```

Ajuste `<source_id>` para o identificador retornado pela API.
A operação remove os chunks; o arquivo físico localizado em `UPLOAD_DIR` é
removido também quando o caminho continua dentro desse diretório.

## Instruções do usuário

Cada usuário autenticado pode salvar uma instrução persistente no PostgreSQL.
Ela é usada automaticamente nas respostas de `/query` e `/query/stream`, em
todas as rodadas de geração, mas não na reescrita da busca. A aplicação
mantém apenas uma instrução por usuário:

```bash
curl -X PUT -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"content":"Você é um pesquisador. Use doc.pdf como contexto e YYY.csv como lista de possíveis artigos."}' \
  http://127.0.0.1:8000/api/v1/instructions
curl -H "Authorization: Bearer $ACCESS_TOKEN" \
  http://127.0.0.1:8000/api/v1/instructions
curl -X DELETE -H "Authorization: Bearer $ACCESS_TOKEN" \
  http://127.0.0.1:8000/api/v1/instructions
```

`PUT` cria ou substitui o texto completo, de 1 a 10.000 caracteres, e rejeita
texto composto apenas por espaços. `GET` retorna `{"content": null}` quando
não existe instrução. `DELETE` remove a instrução (204), inclusive quando já
está ausente. As instruções são privadas do usuário autenticado e armazenadas
até serem substituídas ou removidas; proteja o banco e seus backups.

Os arquivos precisam ser enviados e indexados separadamente. Nomes citados
no texto são apenas orientação para o modelo: não restringem a busca nem
garantem que um arquivo ou seu conteúdo integral seja recuperado. A busca
continua limitada aos documentos do próprio usuário e ao orçamento de contexto.
O modelo recebe as instruções adicionais junto às regras gerais de resposta,
mas seguir prioridades e orientações não é garantido. Não use instruções como
mecanismo de controle de acesso. Elas aumentam o custo de entrada em cada
rodada e não estão incluídas no orçamento de contexto.

## Consultar

```bash
curl -H "Authorization: Bearer $ACCESS_TOKEN" -H "Content-Type: application/json" \
  -d '{"question":"Qual é a conclusão do documento?","k":7}' \
  http://127.0.0.1:8000/api/v1/query
```

Corpo da requisição:

- `question`: texto obrigatório, entre 1 e 10.000 caracteres;
- `k`: inteiro entre 1 e 20; padrão 7.
- `history`: lista opcional de mensagens anteriores, da mais antiga à mais
  recente; padrão `[]`. Cada mensagem tem `role` (`user` ou `assistant`) e
  `content` (texto não vazio, até 10.000 caracteres). Envie no máximo 100
  mensagens em pares alternados, começando por `user` e terminando por
  `assistant`. Não inclua a pergunta atual nessa lista.
- `model_id`: ID opcional de `/models`. Se omitido, usa `BEDROCK_MODEL_ID`
  existente, mesmo que não conste do catálogo. Um ID explícito desconhecido
  retorna `422`. A escolha vale para reescrita e todas as rodadas do agente.

Para selecionar Sonnet 4.6, por exemplo, inclua
`"model_id": "us.anthropic.claude-sonnet-4-6"` no corpo da consulta;
o mesmo campo funciona em `/api/v1/query/stream`.

Exemplo de acompanhamento:

```json
{
  "question": "Qual é o prazo?",
  "history": [
    {"role": "user", "content": "Qual é o plano de migração?"},
    {"role": "assistant", "content": "O plano prevê uma migração gradual."}
  ]
}
```

O campo `cost` é adicionado a cada resposta. `estimated_cost_usd` é uma string
decimal quando `complete` é verdadeiro e `null` caso contrário; não interprete
`null` como custo zero. `incomplete_reasons` explica contadores ou preços
desconhecidos. `calls` contém os tokens retornados pelo Bedrock por chamada,
sem texto privado: reescrita, gerações após ferramentas e embeddings de busca,
inclusive embeddings adicionais feitos por ferramentas com o wrapper da
aplicação. O exemplo de `calls` vazio é ilustrativo de uso indisponível.
Escritas de cache não nulas exigem contagens separadas de 5 minutos e 1 hora;
sem essa distinção o valor é incompleto. Os modelos do catálogo não suportam
cache implícito; quando a requisição não usa `cache_control`, contadores de
cache omitidos significam zero. Em outros casos, contadores omitidos deixam o
valor incompleto, assim como modelo ou região sem preço verificado. A
indexação/upload não faz parte deste cálculo.

Essa é uma estimativa de inferência, não uma fatura: preços podem mudar e não
inclui impostos, descontos, cobrança de serviços externos, outros níveis de
serviço, provisionamento ou custos adicionais de infraestrutura. A ferramenta
atual pesquisa seções no banco sem embedding adicional. Ferramentas futuras
precisam usar os wrappers síncronos da aplicação e manter o contexto de
execução; chamadas diretas ao SDK ou em threads independentes não são
observadas. Custos de chamadas com falha também podem não ser conhecidos.
Consulte a fatura AWS para o valor definitivo.

O cliente mantém e envia a conversa em cada chamada; não há armazenamento de
conversa nem resumo no servidor. O servidor retém os pares completos mais
recentes que cabem em `HISTORY_TOKEN_BUDGET`, descartando os mais antigos. Se
o par mais recente não couber, nenhum histórico é usado. Quando há histórico
retido, uma chamada adicional ao Claude reescreve a pergunta como uma busca
independente, usando o histórico para resolver referências. O modelo é
instruído a preservar a intenção e não alterar perguntas já independentes.
O histórico é enviado como dados, não como instruções; isso reduz, mas não
elimina, o risco de instruções maliciosas no conteúdo. O embedding é gerado
somente para a busca reescrita. A resposta continua usando a pergunta original
e o histórico retido, inclusive durante chamadas de ferramentas.

Essa chamada adicional gera custo de tokens e latência. Sem histórico retido
(inclusive se o orçamento descartar todos os pares), a busca usa a pergunta
original, sem chamada de reescrita, como antes. Formato ou ordem inválidos
retornam `422`.

Exemplo de resposta:

```json
{
  "answer": "Texto gerado pelo modelo.",
  "sources": [
    {
      "filename": "documento.pdf",
      "page": 3,
      "section": ["Introdução"],
      "chunk_index": 4
    }
  ],
  "cost": {
    "model_id": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
    "region": "us-east-1",
    "currency": "USD",
    "complete": false,
    "estimated_cost_usd": null,
    "incomplete_reasons": ["claude_usage_not_observed", "embedding_usage_not_observed"],
    "calls": [],
    "price_checked_at": "2026-11-22"
  }
}
```

`sources` contém metadados dos chunks recuperados; os campos podem ser nulos
quando o formato ou o carregador não fornece aquela informação. Apenas chunks
inteiros do contexto inicial que efetivamente couberam e foram enviados são
listados, na ordem da busca. Um chunk grande pode ser omitido mesmo quando há
espaço para outro menor. Resultados adicionais de ferramentas não são
incluídos em `sources`.

`CONTEXT_TOKEN_BUDGET` é compartilhado entre o texto formatado dos chunks
iniciais e os resultados das ferramentas ao longo de todas as rodadas. Os
resultados podem ser cortados; o modelo recebe um aviso de corte ou de
esgotamento. Os avisos e a estrutura das mensagens não contam nesse orçamento.
Mesmo com orçamento zero o modelo ainda recebe a pergunta e as instruções.

Ambos os orçamentos usam **uma estimativa de um token por byte UTF-8**, não o
tokenizador do provedor. Caracteres Unicode podem ocupar vários bytes. Para
histórico, a estimativa inclui a serialização JSON e os papéis das mensagens;
para contexto, inclui o texto formatado e separadores. O formato interno do
modelo, instruções, pergunta, definições e chamadas de ferramentas e avisos
não são limitados por esses orçamentos. Portanto, eles não garantem um limite
real de tokens nem evitam erros de tamanho do modelo ou do embedding. A
reescrita é gerada por modelo e pode alterar o sentido ou perder detalhes,
afetando a relevância. Erros do Bedrock são propagados, sem busca alternativa;
reescritas vazias ou incompletas (por exemplo, truncadas pelo limite de 2048
tokens de saída) também falham explicitamente antes da busca. Esses casos e o
esgotamento do número máximo de rodadas resultam em erro de servidor, não em
resposta inventada.

Em nível de log `INFO`, cada chamada síncrona ao Claude ou ao modelo de
embedding registra o modelo, uma estimativa do corpo JSON inteiro e os números
de tokens informados pelo provedor quando disponíveis (`None` quando ausentes).
Para Claude, o corpo estimado inclui instruções, papéis, histórico, definições
de ferramentas, chamadas e resultados; não inclui possível overhead interno do
provedor. Contagens de cache são registradas quando fornecidas. Esses logs não
incluem o texto da conversa ou dos documentos; o relatório de uso da API
contém apenas contagens e identificadores, não os textos.
A chamada adicional é identificada por `operation=query_rewrite`.
Para ativar os logs `INFO` ao iniciar a aplicação, por exemplo:

```bash
uv run python -c "import logging, uvicorn; logging.basicConfig(level=logging.INFO); uvicorn.run('my_agent.api:app', host='127.0.0.1', port=8000)"
```

Outras bibliotecas também podem registrar mensagens nesse nível; configure a
política de logs do ambiente conforme necessário.

## Consultar com streaming

`POST /api/v1/query/stream` aceita o mesmo corpo, autenticação e validação de
`/query`, que continua disponível. A resposta é `text/event-stream`: cada
evento contém `event` e `data`, sendo `data` um objeto JSON.

- `status`: `{"phase":"retrieval"}`, `"generation"` ou `"tool"`.
- `delta`: `{"text":"..."}` contém um trecho de texto, não necessariamente
  um token inteiro. Concatene os trechos em ordem.
- `reset`: `{}` descarta o texto provisório da rodada atual quando o modelo
  solicita uma ferramenta. O cliente deve limpar esse texto antes de continuar.
- `sources`: `{"sources":[...]}`, com os mesmos chunks iniciais de `/query`.
- `done`: `{"cost":{...}}` indica conclusão; somente então a resposta deve ser
  considerada completa e incluída no histórico da conversa.
- `error`: `{"message":"Query streaming failed."}` indica falha, sem `done`.
  Descarte a resposta parcial ou identifique-a como incompleta.

Após o início da resposta, erros são comunicados pelo evento `error` e não
por um novo status HTTP. Uma conexão encerrada sem `done` também é incompleta.
O custo tem a mesma semântica da consulta convencional; falhas e desconexões
podem gerar cobrança mesmo sem relatório final. Não repita automaticamente
requisições incompletas sem considerar custo e texto já exibido.

Exemplo de cliente de mesma origem usando `fetch`, pois `EventSource` não
suporta POST com corpo e cabeçalho de autorização:

```javascript
const response = await fetch("/api/v1/query/stream", {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    "Authorization": `Bearer ${accessToken}`,
  },
  body: JSON.stringify({ question: "Qual é a conclusão?" }),
});
if (!response.ok || !response.body) throw new Error("Consulta falhou");
const reader = response.body.getReader();
const decoder = new TextDecoder();
let buffer = "";
let answer = "";
let complete = false;
while (true) {
  const { value, done } = await reader.read();
  buffer += decoder.decode(value, { stream: !done });
  let end;
  while ((end = buffer.indexOf("\n\n")) !== -1) {
    const frame = buffer.slice(0, end);
    buffer = buffer.slice(end + 2);
    const event = frame.split("\n").find(line => line.startsWith("event: "));
    const data = frame.split("\n").find(line => line.startsWith("data: "));
    if (!event || !data) continue;
    const payload = JSON.parse(data.slice(6));
    switch (event.slice(7)) {
      case "delta": answer += payload.text; break;
      case "reset": answer = ""; break;
      case "sources": console.log("Fontes", payload.sources); break;
      case "done": complete = true; console.log("Custo", payload.cost); break;
      case "error": throw new Error(payload.message);
    }
    // Atualize a interface com `answer`; ele é provisório até `done`.
  }
  if (done) break;
}
if (!complete) throw new Error("Fluxo interrompido");
```

O acesso ao Bedrock precisa da permissão `bedrock:InvokeModelWithResponseStream`
e de um modelo compatível com streaming. A reescrita da pergunta, o embedding e
a busca ocorrem antes do primeiro texto; ferramentas podem adicionar pausas.
Configure proxies/gateways para não armazenar a resposta em buffer e permita
timeouts adequados. A desconexão encerra o fluxo de origem após a operação
Bedrock bloqueante em andamento retornar; não garante interrupção imediata da
geração ou da cobrança. O comando local continua imprimindo a resposta inteira.

## Verificar saúde

```bash
curl http://127.0.0.1:8000/api/v1/health
```

O resultado inclui conexão e presença da extensão `vector`, sem contagem.
Se o banco estiver indisponível ou sem a extensão, a resposta usa HTTP 503 e
informa somente o status de disponibilidade e os indicadores seguros do banco;
mensagens internas de exceção não são enviadas ao cliente.

## Comandos locais

Reindexar arquivos locais em `UPLOAD_DIR`, exceto `_api_owned`, no escopo
legado sem proprietário:

```bash
uv run src/my_agent/my_rag.py --reindex
```

Consultar uma pergunta por linha de comando:

```bash
uv run src/my_agent/my_rag.py --question "Qual é a conclusão?"
```

O comando imprime a resposta e um relatório JSON `Custo estimado`. Para
consultar o catálogo ou selecionar um perfil apenas nessa pergunta:

```bash
uv run src/my_agent/my_rag.py --list-models
uv run src/my_agent/my_rag.py --question "Qual é a conclusão?" \
  --model-id us.anthropic.claude-sonnet-4-6
```

Sem `--question`, o comando solicita a pergunta interativamente. Sem
`--model-id`, preserva o valor configurado de `BEDROCK_MODEL_ID`.

O modo administrativo abaixo apaga **todos** os embeddings, incluindo os de
todos os usuários da API, antes da reindexação. Arquivos da API ficam no disco,
mas não são reindexados. Execute somente se essa perda for intencional:

```bash
uv run src/my_agent/my_rag.py --reset-and-index
```
