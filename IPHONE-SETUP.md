# G1 no iPhone

PC Tailscale IP: `<IP-Tailscale-do-PC>` · porta `47821` · o G1 tem de estar aberto no PC.

## 1. Tailscale
1. App Store → instalar **Tailscale**.
2. Entrar com a mesma conta do PC (Eliteagy) → aceitar o perfil VPN → ligar.
3. No PC: `tailscale status` tem de mostrar o iPhone.

## 2. Chave (token)
No PC, depois do iPhone aparecer na Tailscale:
```
tailscale file cp "config/remote_token.txt" <nome-do-iphone>:
```
No iPhone aparece em Ficheiros → Tailscale. Copiar o texto.

## 3. Página (atalho no ecrã)
Safari → `http://<IP-Tailscale-do-PC>:47821/` → colar a chave → Enviar.
Partilhar → **Adicionar ao ecrã principal** → nome "G1".

## 4. Siri Shortcut "Ei G1"
App Atalhos → + → nome **Ei G1**. Ações, por ordem:
1. **Ditar texto** (idioma: Português (Portugal), parar: após pausa).
2. **Obter conteúdo do URL**
   - URL: `http://<IP-Tailscale-do-PC>:47821/ask`
   - Método: **POST**
   - Cabeçalhos: `Authorization` = `Bearer <colar a chave>`
   - Corpo do pedido: **JSON** → campo `text` (Texto) = variável *Texto ditado*.
3. **Obter valor do dicionário** → chave `reply` → do *Conteúdo do URL*.
4. **Falar texto** → *Valor do dicionário* (voz PT-PT).

Usar: "Ei Siri, Ei G1" → falar o pedido → o iPhone lê a resposta.
Respostas longas podem demorar uns segundos (o G1 espera pela resposta falada).

## Problemas
- Sem resposta / timeout: G1 fechado no PC, Tailscale desligado no iPhone, ou firewall do Windows (regra TCP 47821 só para 100.64.0.0/10).
- 401: chave errada → colar outra vez.
