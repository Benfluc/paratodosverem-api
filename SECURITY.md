# Segurança

## Como reportar uma falha

Não abra uma issue pública. Use **Security → Report a vulnerability** neste repositório
(relato privado do GitHub) ou escreva para o mantenedor. Descreva o problema, como reproduzir
e o impacto. A resposta vem em até 7 dias.

## Auditoria de 02/12/2026

Revisão do código, do histórico do repositório, das dependências e da API publicada no Render.
Cada falha corrigida tem um teste que a reproduz (`backend/tests/test_seguranca.py` e
`backend/tests/test_gemini_resiliencia.py`).

| # | Gravidade | Falha encontrada | Correção |
|---|---|---|---|
| 1 | **Alta** | Limite por IP contornável: o IP era lido do `X-Forwarded-For`, que o Render repassa sem limpar, e o uvicorn rodava com `--forwarded-allow-ips='*'`. Com IPs inventados, 20 de 20 pedidos passavam com limite de 3. | IP lido só de `CLIENT_IP_HEADERS` (no Render, `cf-connecting-ip`, definido pelo Cloudflare); `x-forwarded-for` é sempre ignorado; uvicorn com `--no-proxy-headers`. |
| 2 | **Alta** | *Decompression bomb*: um PNG de 57 KB com 60 MP era aceito e ocupava ~171 MB de RAM (o Pillow só bloqueia acima de 2x o limite). Três pedidos simultâneos derrubariam a instância gratuita (512 MB). | Resolução conferida no cabeçalho, antes de decodificar; limite reduzido para 25 MP. |
| 3 | Média | Sem teto global: mesmo com limite por IP, muitos IPs juntos esgotariam a cota do Gemini (ou gerariam fatura num provedor pago). | `DAILY_LIMIT` (padrão 300/dia); acertos de cache não contam. |
| 4 | Média | Upload gigante era recebido inteiro (disco e banda) antes de ser recusado. | Middleware corta em 413 pelo `Content-Length` e também conta os bytes de envios *chunked*. |
| 5 | Média | Chamada ao modelo sem tempo máximo: respostas travadas prendiam o servidor. | `PROVIDER_TIMEOUT_SECONDS` (30 s) no Gemini e no Claude. |
| 6 | Média | Mensagens de erro do Google repassadas cruas ao visitante (nomes de modelos e detalhes internos de configuração). | Mensagem genérica para o visitante; detalhes só no log do servidor. |
| 7 | Média | Modelo reserva `gemini-2.5-flash` restrito a contas antigas (erro 404 para usuários reais), e um 404 interrompia a lista de reservas. | Reservas `gemini-3.1-flash-lite,gemini-3.5-flash-lite`; um 404 passa para o próximo modelo. |
| 8 | Baixa | Memória do limitador crescia sem limite com identificadores inventados. | Limpeza periódica e teto de 50 mil clientes (acima disso, falha fechada). |
| 9 | Baixa | SSRF: portas arbitrárias (varredura de portas), endereços NAT64 (`64:ff9b::/96`) aceitos e risco de *DNS rebinding*. | Só portas 80/443; IPv6 que embute IPv4 é desembrulhado; o IP do socket conectado é conferido antes de ler a resposta; `trust_env=False`. |
| 10 | Baixa | Sem cabeçalhos de segurança (clickjacking, *MIME sniffing*). | `nosniff`, `X-Frame-Options: DENY`, HSTS, `Referrer-Policy`, `Permissions-Policy` e CSP estrita em `/demo`. |
| 11 | Baixa | Texto devolvido pela IA sem limpeza (injeção de instruções via texto escrito na imagem). | Remoção de caracteres invisíveis e de controle; tamanho máximo por campo. |
| 12 | Baixa | `/health` expunha o número de itens em cache; erros de validação ecoavam o valor enviado. | Removido; erros mostram só o campo e a mensagem. |
| 13 | Baixa | Sem `.dockerignore`: um build local copiaria `.env` e o cache para a imagem. | `.dockerignore` adicionado. |
| 14 | Baixa | Dependências sem versão fixa e `pytest` na imagem de produção. | Versões fixas, `requirements-dev.txt` separado, Dependabot e CI com `pip-audit`. |

**O que foi verificado e estava correto:** nenhum segredo no histórico do git (busca manual e
`detect-secrets` em todos os commits); `.env` fora do repositório; `pip-audit` sem
vulnerabilidades conhecidas; `/openapi.json` sem dados internos; `/demo/.env` e *path traversal*
(`/demo/../`) bloqueados no Render; container sem root; comparação de chaves de API em tempo
constante; saída da IA inserida no DOM via `textContent`/`setAttribute` (sem XSS).

## Riscos residuais conhecidos

- **Demonstração pública:** sem `API_KEYS`, qualquer pessoa pode usar a API até os limites. É intencional para o portfólio.
- **Limites em memória:** zeram quando o servidor reinicia ou "dorme" no plano gratuito. Com várias instâncias, troque por Redis.
- **SSRF cego por DNS rebinding:** o IP conectado é conferido antes de ler a resposta, mas o pedido GET já terá sido enviado. Para eliminar, use um proxy de saída com lista de bloqueio.
- **CSP com `'unsafe-inline'`:** a página de demonstração tem script e estilo embutidos. Mover para arquivos permitiria remover essa exceção.
- **Injeção via imagem:** texto escrito na imagem ainda pode influenciar a descrição (nunca vira código, só texto).
- **Privacidade no plano gratuito do Gemini:** o Google usa os dados enviados para melhorar seus produtos. A página avisa para enviar só imagens que podem ser compartilhadas.

## Configurações que só o dono da conta pode ativar

**GitHub** (Settings → Code security): *Secret scanning* + *Push protection*, *Dependabot alerts*,
*Private vulnerability reporting* e, em Branches, uma regra para `main` exigindo o CI verde.
Mantenha a verificação em duas etapas ativa na conta.

**Render** (Environment): confira `CLIENT_IP_HEADERS=cf-connecting-ip,true-client-ip`,
`GEMINI_FALLBACK_MODELS=gemini-3.1-flash-lite,gemini-3.5-flash-lite` e `DAILY_LIMIT`; apague
`TRUST_PROXY`, se existir (não é mais usada). Restrinja a chave do Gemini no Google AI Studio /
Google Cloud ao uso da *Generative Language API*.
