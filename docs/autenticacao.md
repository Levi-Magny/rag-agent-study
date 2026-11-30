# Cognito e acesso privado

## Preparação

1. Na AWS, crie um **Cognito User Pool Essentials** na região escolhida.
   Limite o cadastro aos usuários autorizados, por exemplo criando-os como
   administrador; desative cadastro público se não precisar dele.
2. Crie um app client **público**, sem client secret para o navegador. Ative
   OAuth 2.0 authorization code grant com PKCE (S256), escopos adequados
   (incluindo `openid`), domínio Cognito e URLs exatas HTTPS de callback e
   logout. Não habilite client credentials/M2M para esse client de usuários.
3. Configure MFA por aplicativo autenticador TOTP no user pool e determine
   se será obrigatório ou opcional; oriente os usuários no cadastro do TOTP
   e estabeleça processo seguro de recuperação. A API valida o access token;
   não verifica a presença de um claim de MFA a cada requisição. A obrigação
   de MFA é configurada e aplicada pelo Cognito.
4. Configure o backend, sem client secret ou credenciais de usuário:

   ```text
   COGNITO_ISSUER=https://cognito-idp.REGIAO.amazonaws.com/REGIAO_POOLID
   COGNITO_CLIENT_ID=ID_DO_APP_CLIENT
   # Opcional: quando definido, exige aud com a URI exata do recurso
   # COGNITO_AUDIENCE=https://example.com/api
   ```

   Use os valores reais do pool. O issuer deve corresponder exatamente ao
   `iss` do token. O proprietário é o par `(issuer, sub)` verificado:
   outro pool com o mesmo `sub` não acessa os documentos anteriores. Reinicie
   o processo ao alterar configurações.
5. Aplique `uv run alembic upgrade head` antes de iniciar. Veja
   [banco e migrações](banco-migracoes.md) para dados legados e CLI.

## Frontend

Redirecione o usuário ao login Cognito usando code + PKCE, valide `state` e
troque o código pelo token usando o verifier. Envie o **access token**, não o
ID token, em cada requisição protegida:

```javascript
const response = await fetch("/api/v1/documents", {
  headers: { Authorization: `Bearer ${accessToken}` },
});
```

O proxy deve encaminhar `Authorization` sem registrar seu valor. Não envie
`sub`, `user_id` ou cabeçalhos de identidade como autorização; o backend
deriva a identidade apenas do token assinado. Evite armazenar tokens em locais
acessíveis a scripts não confiáveis; use CSP, proteja contra XSS e nunca
inclua tokens em URLs ou logs.

Tokens com `token_use=access`, `client_id` configurado e assinatura RS256 são
validados contra JWKS do issuer, `exp`, `nbf` quando presente e `sub`. Tokens
M2M com `sub` igual ao client ID são rejeitados. Sem `COGNITO_AUDIENCE`,
aceitam-se apenas tokens sem `aud`. Quando configurado, o claim `aud` é
obrigatório e deve conter o valor exato configurado. `client_id` não é `aud`.

Credenciais ausentes ou inválidas retornam `401`; configuração inválida ou
JWKS indisponível retornam `503` sem detalhes internos. As chaves são mantidas
em cache por até cinco minutos; mudanças de chave podem levar até 30 segundos
para serem reconhecidas. A validação offline **não detecta revogação ou logout
imediatamente**: um token já emitido pode continuar válido até seu `exp`.
Configure validade curta e considere controles adicionais para revogação rápida.

## Implantação

Mantenha FastAPI, PostgreSQL e diretório de uploads em rede privada, com acesso
ao Cognito JWKS via HTTPS e ao Bedrock conforme necessário. Disponibilize ao
frontend um proxy HTTPS ou gateway controlado que encaminhe `/api/v1` para a
API. Preferir mesma origem evita configuração CORS; acesso cross-origin exige
política CORS explícita e restrita no proxy. Proteja rede, banco, backups e
arquivos: o isolamento da API não impede acesso direto de administradores ou
processos ao banco/disco. `health` e `models` são públicos, portanto restrinja
também esses endpoints na rede se necessário. Processamento é síncrono; ajuste
limites e timeouts no proxy sem registrar conteúdo privado.
