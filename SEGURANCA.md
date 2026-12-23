# Segurança — Site_CIEVS

Controles implementados em `Site_CIEVS.py`:

- **Conteúdo das fontes não vira código:** todo título, resumo, fonte, região e data (tanto dos feeds RSS quanto do HTML de `/noticias` do portal FVS-RCP) passam por `html.escape` antes de entrar no HTML. Links só são aceitos com esquema `http` ou `https` e host válido (`_url_segura`); `javascript:`, `data:` e links com caracteres de controle são descartados na coleta e, como defesa em profundidade, também não viram `href` na renderização. O painel não carrega scripts, fontes nem imagens do portal da FVS — apenas lê os dados e exibe atalhos para o portal.
- **Servidor sem debug, sem servir arquivo do disco:** apenas `BaseHTTPRequestHandler` com rotas fixas (`/`, `/atualizar`, `/privacidade`, `/favicon.ico`). Qualquer outro caminho retorna 404. Erros internos são registrados apenas no console e devolvidos ao cliente como mensagem genérica (sem traceback). Cabeçalho `Server` não divulga versão do Python; respostas incluem `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: no-referrer` e `Content-Security-Policy` sem recursos externos.
- **Restrição à rede interna:** `HOST=0.0.0.0`, `PORT=3000`, sem redirecionamento de porta no roteador. Além do firewall, o servidor verifica o IP de origem contra `REDE_PERMITIDA` (padrão `192.168.0.0/16, 127.0.0.1/32`) e responde 403 fora dessa faixa. Para restringir aos PCs do CIEVS, definir `REDE_PERMITIDA` com os IPs/CIDRs confirmados.
- **Senha opcional (desligada por padrão):** definir `SENHA_ACESSO` no ambiente para exigir autenticação HTTP Basic (usuário institucional, ex.: `cievs`). Comparação em tempo constante (`hmac.compare_digest`). Sem senha, nenhuma autenticação é pedida. Como trafega em HTTP na rede interna, usar somente nesse escopo.
- **Log mínimo:** `acesso.log` registra apenas data/hora, rota e status — sem IP, sem User-Agent, sem cookies. Purga automática de registros com mais de 90 dias na inicialização e a cada gravação. Desativar com `LOG_ACESSO=0`.

## Pendência: Firewall do Windows

A criação da regra exige privilégio de Administrador e não pôde ser feita por esta sessão. Após confirmar os IPs dos computadores do CIEVS, executar **uma vez** no PowerShell como Administrador:

```powershell
# Liberação para toda a rede interna (192.168.0.0/16):
New-NetFirewallRule -DisplayName "Site_CIEVS (TCP 3000 - rede interna)" `
  -Direction Inbound -Protocol TCP -LocalPort 3000 -Action Allow `
  -Profile Private -RemoteAddress 192.168.0.0/16

# Ou, de preferência, restrito aos IPs confirmados dos PCs do CIEVS:
New-NetFirewallRule -DisplayName "Site_CIEVS (TCP 3000 - CIEVS)" `
  -Direction Inbound -Protocol TCP -LocalPort 3000 -Action Allow `
  -Profile Private -RemoteAddress "192.168.2.10,192.168.2.11"
```

Não substituir os IPs de exemplo por endereços não confirmados. Se o perfil da rede for "Público", ajustar `-Profile` conforme o ambiente.
