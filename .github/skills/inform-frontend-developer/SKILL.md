---
name: inform-frontend-developer
description: Communicate backend API changes to the frontend-developer agent in the sibling frontend project using Copilot CLI.
---

# Informar o frontend-developer

Use esta skill quando o usuário pedir para comunicar mudanças do backend ao
agente de frontend. Comunicar não significa implementar a integração.

## Preparar a mensagem

1. Verifique as alterações relevantes no código e na documentação atuais.
   Não presuma que um contrato antigo ainda esteja correto.
2. Resuma os endpoints, campos e tipos, valores opcionais e padrões, erros,
   compatibilidade, limitações e orientações de apresentação relevantes.
   Inclua exemplos ou caminhos da documentação quando ajudarem.
3. Não inclua credenciais, dados privados, conteúdo de documentos ou trechos
   de código sensíveis. Não envie arquivos automaticamente.
4. Verifique que `copilot` está disponível e que o projeto de frontend contém
   `.github/agents/frontend-developer.agent.md`. O caminho usual é
   `~/git/agent-frontend`; caso não exista, peça o caminho ao usuário.

## Enviar pelo Copilot CLI

Inicie uma sessão no projeto de frontend, selecionando o agente. Substitua a
mensagem de exemplo pelo resumo verificado e, ao montar o comando, preserve
seu conteúdo como um único argumento, sem interpolação de shell:

```bash
copilot -C "$HOME/git/agent-frontend" --trust-folder \
  --agent frontend-developer --no-ask-user --disable-builtin-mcps \
  --silent -p 'MENSAGEM VERIFICADA. Apenas confirme o recebimento; nao altere arquivos nem execute comandos.'
```

`--trust-folder` carrega a configuração do projeto apenas para essa sessão.
Não use `--allow-all`, `--yolo` ou permissões de edição para uma comunicação.
Se o usuário solicitar implementação, trate-a como uma tarefa separada e
autorize somente as ferramentas necessárias.

## Confirmar e relatar

- Aguarde a conclusão e confira a saída do agente: sucesso do comando por si
  só não prova que a mensagem foi compreendida.
- Se houver erro no contrato enviado, envie uma correção explícita e confirme
  novamente. Não use `--continue` para tentar retomar uma sessão desconhecida.
- Uma confirmação em uma sessão não garante memória em sessões futuras.
  Informe ao usuário o resultado e que não houve implementação, quando for
  o caso. Se o CLI ou agente falhar, reporte o erro sem afirmar que recebeu.
