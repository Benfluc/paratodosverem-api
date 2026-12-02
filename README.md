# #ParaTodosVerem API

API que recebe uma imagem e devolve **texto alternativo (`alt`)** e uma **descrição no estilo #ParaTodosVerem**, gerados por um modelo de visão. Um script de uma linha leva o recurso a qualquer site, sem que o site precise construir nada do zero.

> Projeto de portfólio. Roda de graça usando o plano gratuito da API do Gemini, e troca para um provedor pago (Claude) mudando só uma variável de ambiente.

## O que tem aqui

| Peça | O que faz |
|---|---|
| `backend/` | API em FastAPI: upload ou URL, redimensionamento, cache, limite de requisições, chave de API e provedor de IA trocável |
| `frontend/index.html` | Página de demonstração: envia uma imagem e mostra o alt, a legenda e o HTML pronto |
| `frontend/snippet/paratodosverem.js` | Script para sites: preenche o `alt` das imagens que não têm |
| `frontend/snippet/exemplo.html` | Página de teste do script |
| `backend/tests/` | 30 testes automatizados (sem gastar cota de IA) |

## Arquitetura

```
Site do cliente ──(snippet JS)──┐
Página de demonstração ─────────┤
                                ▼
                     POST /v1/describe
                                │
        ┌───────────────────────┼─────────────────────────┐
        │ 1. chave de API / limite por IP                 │
        │ 2. obtém a imagem (upload ou URL com anti-SSRF) │
        │ 3. consulta o cache (SQLite, por hash)          │──► acerto: devolve na hora, custo zero
        │ 4. reduz a imagem para 1024 px (menos tokens)   │
        │ 5. chama o provedor: Gemini | Claude | mock     │
        │    (503/429: tenta de novo e usa modelo reserva)│
        │ 6. valida o JSON e salva no cache               │
        └─────────────────────────────────────────────────┘
```

### Resposta

```json
{
  "alt": "Tênis de corrida branco com detalhes em verde, visto de lado",
  "descricao_longa": "#ParaTodosVerem: tênis de corrida branco ...",
  "contem_texto": false,
  "texto_na_imagem": "",
  "decorativa": false,
  "provedor": "gemini",
  "modelo": "gemini-3.5-flash",
  "cache": false,
  "tempo_ms": 1840,
  "uso": { "tokens_entrada": 1350, "tokens_saida": 160 }
}
```

O campo `uso` registra os tokens gastos em cada chamada. É com ele que se calcula o custo real por imagem antes de virar produto.

## Rodar localmente

Requer Python 3.11 ou superior.

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate    |    Linux/Mac: source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env        # no Windows: copy .env.example .env
# edite o .env e cole sua GEMINI_API_KEY (gratuita em https://aistudio.google.com/apikey)

uvicorn app.main:app --reload
```

- Demonstração: http://localhost:8000/demo/
- Documentação interativa (Swagger): http://localhost:8000/docs
- Teste do snippet: http://localhost:8000/demo/snippet/exemplo.html

Sem chave nenhuma, use `PROVIDER=mock` para desenvolver a interface sem IA.

### Testes

```bash
cd backend
pytest -q
```

### Chamando pela linha de comando

```bash
curl -X POST http://localhost:8000/v1/describe \
  -F "imagem=@minha-foto.jpg" \
  -F "contexto=Página de produto de uma loja de calçados" \
  -F "idioma=pt-BR"

# ou por URL
curl -X POST http://localhost:8000/v1/describe -F "image_url=https://picsum.photos/id/237/800/600"
```

## Usar no seu site (snippet)

```html
<script src="https://SUA-API/demo/snippet/paratodosverem.js"
        data-api="https://SUA-API" defer></script>
```

- Só altera `<img>` **sem** o atributo `alt`. `alt=""` é tratado como decorativa e respeitado.
- `data-ptv-ignorar`: o script não mexe na imagem.
- `data-ptv-legenda`: mostra a legenda #ParaTodosVerem visível abaixo da imagem.
- Descreve as imagens só quando elas se aproximam da tela, trata as que entram depois (carrosséis, rolagem infinita) e guarda os resultados na sessão do navegador.
- O site precisa estar em `ALLOWED_ORIGINS`.

> O snippet resolve o problema na hora, mas a solução ideal é gravar o `alt` no próprio site (no CMS, no momento do upload). Assim o texto fica fixo, pode ser revisado e também é lido por buscadores.

## Publicar de graça

**API e demonstração juntas no Render** (a demonstração fica em `/demo`):

1. Suba este repositório para o GitHub (o `.env` fica de fora pelo `.gitignore`).
2. No Render: **New → Blueprint** e aponte para o repositório (usa o `render.yaml`).
3. Em **Environment**, preencha `GEMINI_API_KEY` e ajuste `ALLOWED_ORIGINS`.

O `Dockerfile` também serve para o Hugging Face Spaces (SDK Docker, porta 8000).

**Demonstração no GitHub Pages (opcional):** publique a pasta `frontend/`, troque `API_PADRAO` no `index.html` pelo endereço da API (ou abra com `?api=https://SUA-API`) e inclua `https://SEU-USUARIO.github.io` em `ALLOWED_ORIGINS`.

### Limitações dos planos gratuitos

- A API do Render no plano gratuito "dorme" sem uso, e a primeira requisição depois disso demora.
- O disco é temporário: o cache SQLite se perde a cada reinício. Para cache durável, use o Supabase.
- O plano gratuito do Gemini tem limite de requisições por minuto e por dia, e **o Google usa os dados enviados para melhorar seus produtos**. Na demonstração, use só imagens próprias ou de banco livre.
- Planos gratuitos mudam com frequência: confira as condições atuais antes de publicar.

## Configuração (`.env`)

| Variável | Padrão | Descrição |
|---|---|---|
| `PROVIDER` | `gemini` | `gemini`, `anthropic` ou `mock` |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | — / `gemini-3.5-flash` | Provedor gratuito |
| `GEMINI_FALLBACK_MODELS` | `gemini-3.1-flash-lite,gemini-2.5-flash` | Reservas quando o principal está sobrecarregado (503) ou sem cota (429) |
| `ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL` | — / `claude-haiku-5-5` | Provedor pago |
| `API_KEYS` | vazio | Chaves de clientes (`X-API-Key`). Vazio = demonstração pública |
| `ALLOWED_ORIGINS` | localhost | Sites autorizados (CORS) |
| `RATE_LIMIT_REQUESTS` / `RATE_LIMIT_WINDOW_SECONDS` | `10` / `60` | Limite por IP ou por chave |
| `MAX_UPLOAD_MB` | `8` | Tamanho máximo da imagem |
| `MAX_IMAGE_SIDE_PX` | `1024` | Lado maior enviado ao modelo |

## Segurança e privacidade

- **Anti-SSRF:** URLs que apontam para endereços internos (localhost, rede privada, metadados da nuvem) são recusadas, e cada redirecionamento é revalidado. Risco residual conhecido: *DNS rebinding* entre a validação e o download. Em produção, use um proxy de saída ou fixe o IP resolvido.
- **Chaves de IA ficam só no servidor.** A `data-key` do snippet é pública por natureza, por isso também existem `ALLOWED_ORIGINS` e o limite de requisições. CORS protege só contra navegadores, não contra scripts.
- **Pessoas:** o prompt proíbe identificar pessoas pelo nome e inferir características sensíveis (etnia, religião, saúde etc.).
- **Imagens não são armazenadas:** o cache guarda só o hash da imagem e a descrição gerada.
- O limitador de requisições fica em memória (um processo). Com várias instâncias, troque por Redis.

## Limitações da IA

As descrições são geradas automaticamente e **podem conter erros**: objetos inventados, texto mal transcrito, relevância mal avaliada. A ferramenta deve ser apresentada como um ponto de partida que poupa trabalho, não como garantia de conformidade com a WCAG ou com a Lei Brasileira de Inclusão (Lei 13.146/2015). Em conteúdo sensível, revise antes de publicar.

## Próximos passos

- [ ] Painel para o dono do site revisar e editar as descrições
- [ ] Plugin para WordPress (gera o alt no upload)
- [ ] Cache persistente (Supabase/Postgres) e limitador com Redis
- [ ] Roteamento: modelo leve como padrão e modelo maior para gráficos e infográficos
- [ ] Avaliação de qualidade com um conjunto de imagens rotuladas por pessoas cegas ou com baixa visão

## Licença

MIT
