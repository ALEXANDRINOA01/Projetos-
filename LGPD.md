# Privacidade e LGPD — Site_CIEVS

## Como o monitor nasce conforme

- **Sem cadastro nem coleta de dados pessoais:** não há formulário, conta de usuário nem identificação de quem visita. A senha opcional é compartilhada e institucional, não um cadastro.
- **Sem rastreamento:** nenhum cookie analítico, pixel, script de terceiros ou recurso externo. A preferência «Tela de parede» fica apenas no armazenamento local do navegador do equipamento e não é enviada ao servidor.
- **Log mínimo e com prazo:** `acesso.log` guarda somente data/hora, rota e status. Endereço IP é dado pessoal pela LGPD e **não é registrado**, o mesmo valendo para User-Agent e referenciador. Os registros são apagados automaticamente após **90 dias**.
- **Conteúdo exibido:** apenas manchete, resumo, nome da fonte, região, data e link para a matéria pública original, com base nas notícias públicas do portal FVS-RCP/AM e em fontes RSS de saúde.
- **Escopo:** serviço na rede interna, sem exposição à internet.

A página `/privacidade`, linkada no rodapé do monitor, traz o aviso completo, a base legal (LGPD, art. 7º, II e III), os direitos do titular (art. 18) e o campo do encarregado de dados.

## Único ponto pendente

Preencher `EMAIL_ENCARREGADO_FVS` no início de `Site_CIEVS.py` com o **e-mail oficial do encarregado de dados da FVS**. O campo está marcado como `[PREENCHER: e-mail do encarregado de dados da FVS]` na página de privacidade; nenhum endereço foi inventado.
