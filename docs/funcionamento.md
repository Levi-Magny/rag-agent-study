# Como o agente funciona

## Fluxo de indexação

1. O usuário envia um arquivo pela API ou coloca documentos em `UPLOAD_DIR` e
   executa a reindexação pela linha de comando.
2. O carregador escolhe uma implementação conforme a extensão:
   `.pdf` e `.docx` são processados pelo Docling; `.csv`, `.xls`, `.xlsx`,
   `.xlsm` e Markdown possuem carregadores próprios.
3. Unidades estruturais adjacentes da mesma origem e seção são agrupadas.
4. `RecursiveCharacterTextSplitter` divide o conteúdo em chunks de tamanho
   configurado, com overlap opcional em caracteres.
5. Amazon Titan gera o vetor de cada chunk.
6. O PostgreSQL armazena texto, vetor, metadados, modelo, origem e proprietário
   verificado para uploads API.

Ao reindexar uma origem, a implementação remove e substitui os chunks dessa
origem em uma única transação do banco. Isso evita duplicar os registros do
mesmo arquivo normalizado. O identificador da origem é o SHA-256 do caminho
absoluto normalizado.

## Fluxo de consulta

1. Com histórico retido, Claude reescreve a pergunta como busca independente;
   sem histórico retido, a pergunta é usada diretamente. O provedor configurado
   converte a busca em embedding.
2. pgvector compara o vetor da busca com os vetores armazenados usando
   distância cosseno.
3. Até `k` chunks próximos que cabem no orçamento são enviados ao Claude.
4. O modelo pode chamar a ferramenta `search_by_sections` para buscar exatamente
   um ou mais títulos/seções presentes nos metadados.
5. A resposta e as fontes do contexto inicial enviado são devolvidas pela API.

O orçamento estimado de contexto também limita os resultados de ferramentas;
ele não limita o prompt completo em tokens reais. O cliente é responsável por
manter o histórico. A reescrita adiciona uma chamada ao modelo, com custo e
latência, e pode falhar ou alterar o sentido. Veja [Uso da API](uso-api.md).

O modelo recebe instruções para usar os documentos como fonte principal e
declara quando a resposta não está disponível no contexto. A recuperação não
compartilha apenas chunks do par `(issuer, sub)` autenticado, inclusive na
busca por seção.
Não há fila de processamento.

## Formatos suportados

- PDF: Docling com OCR desabilitado.
- DOCX: Docling.
- CSV: a primeira linha é usada como cabeçalho.
- `.xls`, `.xlsx` e `.xlsm`: uma linha por registro em cada aba, com a aba
  tratada como seção.
- Markdown: títulos funcionam como limites e hierarquia de seções.

PDF composto apenas por imagens pode não produzir texto enquanto o OCR estiver
desabilitado.
