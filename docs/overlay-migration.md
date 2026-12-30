# Alt+Tab Switcher — Migração para o Modo Overlay do Steam

Data do levantamento: **29/12/2026** · Base analisada: **v0.2.5** (`main`, commit `6700164`)
Branch de trabalho: **`overlay`** (a `main` fica intacta até a decisão final)
Ambiente: SteamOS (Game Mode / gamescope 3.17.2), Decky Loader v4.0.0, Steam Client (Chrome 126).

> Este documento registra o levantamento completo do projeto, as decisões tomadas e o passo a passo de cada fase da migração da tela do Switcher (hoje uma janela Tkinter com app falso) para o **modo Overlay nativo do Steam**, desenhado em React dentro do Decky.

---

## 0. Decisões tomadas

| # | Pergunta | Decisão |
|---|---|---|
| 1 | Visual | **Manter o layout atual** (cards/lista, rodapé, painéis). Ganha só transparência/blur e tema nativo. |
| 2 | Navegação por controle (gamepad) | Indiferente para o autor → **entra na Fase 3** (baixo risco, não atrasa o núcleo). |
| 3 | Plano B com Tkinter | **Cortar de vez.** Uma única implementação a manter. O código Tk permanece só no histórico do git (`v0.2.5`). |

Consequência da decisão 3: **não há fallback automático**. Se o Overlay estiver indisponível (API do Steam mudou), o plugin mostra um aviso claro nas configurações e desativa o switcher em vez de tentar outro caminho. Por isso a detecção de recurso (Seção 6) e a limpeza/failsafe (Seção 7) são obrigatórias.

## 1. Resumo do levantamento

- **~45% do daemon** é "desenhar tela no Tk à mão" (coordenadas, hit-test, scroll manual, painéis) → **vira React**.
- **~15%** é gambiarra para conviver com o app falso (777001, briga de foco, supressão do OSD de volume, `REFRONT`, `steal give-up`) → **some**.
- **~25%** é o "cérebro" (teclado, toque, lista de apps, ícones, miniaturas, troca de app, Bluetooth) → **continua em Python**, sem janela.
- **~15%** é ponte com o Steam via CDP escrita à mão, porque o daemon vive fora do Steam → **vira chamada direta** (`SteamClient.*`), com eventos *push* no lugar de polling.
- **Baseline medido (v0.2.5, parado):** **111 MB RSS, 17 threads, ~1% CPU** (o loop do Tk acorda a cada 25 ms mesmo sem uso).

## 2. Inventário do que existe hoje

Linhas aproximadas de [alttab_daemon.py](../alttab_daemon.py) (5.737 linhas), [main.py](../main.py) (450) e [src/index.tsx](../src/index.tsx) (516).

| Bloco | Onde | O que faz | Destino |
|---|---|---|---|
| Boot / infra | L1–205, L5675–5737 | lock de instância única, log, `SIGTERM`, vigia do processo pai | **Fica** (menor) |
| X11 via ctypes | L207–466 | lê/escreve `GAMESCOPECTRL_BASELAYER_APPID`, `GAMESCOPE_FOCUSED_APP`, `FOCUSABLE_APPS/WINDOWS` | **Fica** (troca de app e lista) |
| Teclado/mouse (evdev) | L470–640 | Alt, Tab, Shift, Super, Esc, Enter, setas, botão do meio; hot-plug por netlink | **Fica** |
| Gestos de toque | L642–716, L1161–1277 | borda inferior/superior/cantos + swipes para menus Steam | **Fica** |
| Cliente CDP à mão | L718–840 | WebSocket caseiro para falar com o Steam | **Some** |
| Helpers Steam | L843–977 | `SetRunningApp`, `TerminateApp`, abrir menus, abrir Settings | **Vai pro frontend** |
| Tema/paleta | L979–1160 | amostra CSS do Steam e converte em cores sólidas pro Tk | **Some** (CSS herdado) |
| MRU + anti-roubo de foco | L1279–1465 | último app; trata "Steam roubou o foco" | **MRU fica; anti-roubo some** |
| Janela Tk + app falso | L1467–1522 | janela fullscreen com `STEAM_GAME=777001` | **Some** |
| Info dos apps | L1524–1554 | nome/janela/classe por appid | **Fica** |
| Ícones | L1556–1820 | `_NET_WM_ICON`, librarycache, SteamGridDB, tema, `shortcuts.vdf` | **Fica** |
| Miniaturas | L1823–2100 | `XGetImage` async, detecção de preto (scanout), arte local | **Fica** (muda a entrega) |
| `Session` | L2109–2210, L5348–5660 | Alt+Tab com tolerância 120 ms, sticky (Super/toque/botão do meio), commit/cancel, quick-tap | **Fica** (sem UI) |
| UI Tk (consts, scroll, hit-test) | L2290–2600, L4790–5340 | scroll rápido, toque/mouse/roda | **Some → React** |
| Rodapé + calendário | L4330–4420, L4060–4200 | relógio, bateria, ícones, flyout | **Vira React** |
| Volume (geral + por app) | L2594–3330, L3700–3960 | `wpctl` + API de áudio do Steam via CDP, captura de store por escopo de módulo ES | **React + `SteamClient.System.Audio`** |
| Bluetooth | L3333–3425, L3985–4060 | `bluetoothctl` | **Backend Python fica; painel vira React** |
| Wi-Fi | L3426–3600, L4200–4330 | `nmcli` + store de rede via webpack | **React + `SteamClient.System.Network`** |
| Haptics | L3600–3620 | `TriggerSimpleHapticEvent` | **Frontend** |
| `main.py` | 450 | gerencia o daemon, settings em env vars, watchdog, instalador de gestos | **Fica e cresce (ponte)** |
| `index.tsx` | 516 | só o painel de configurações | **Fica** + ganha o overlay |

## 3. APIs nativas do Steam (verificadas ao vivo)

| Hoje (gambiarra) | Nativo dentro do Decky |
|---|---|
| `wpctl` + CDP + caçar store | `SteamClient.System.Audio`: `GetDevices`, `SetDeviceVolume`, `GetApps`, `SetAppVolume`, `RegisterForDeviceVolumeChanged`, `RegisterForAppVolumeChanged`, `RegisterForAppAdded/Removed` |
| Polling de 2 s do volume por app | Eventos `Register*` (push) |
| `nmcli` + webpack | `SteamClient.System.Network`: `SetWifiEnabled`, `StartScanningForNetworks`, `RegisterForDeviceChanges`, `Device` |
| `/sys/class/power_supply` | `SteamClient.System.RegisterForBatteryStateChanges` |
| Abrir menus por CDP | `MenuStore.OpenMainMenu / OpenQuickAccessMenu` (direto) |
| Fechar app | `SteamClient.Apps.TerminateApp` |
| Supressão do OSD de volume | Deixa de ser problema (ver riscos: z-order) |
| Haptics | `SteamClient.Input.TriggerSimpleHapticEvent` |
| Brilho (novo) | `SteamClient.System.Display.SetBrightness` |
| **Bluetooth** | **Não existe API** → `bluetoothctl` continua no Python |

**Prova do Overlay** (teste de mockup, 29/12): `CompositionStateStore.AddMinimumCompositionStateRequest(2, chave)` ⇒ `STEAM_OVERLAY=1` e `STEAM_INPUT_FOCUS=1` na janela do Steam (`UIComposition.Overlay = 2`). Só efetiva quando existe janela focável não-Steam rodando; caso contrário a composição fica `Opaque` (a tela já é do Steam).

## 4. Arquitetura alvo

```mermaid
flowchart LR
    subgraph SteamUI["Steam (steamwebhelper)"]
        FE["Frontend Decky (React)<br/>overlay + rodapé + painéis"]
        API["SteamClient.* (áudio, rede, bateria, menus, apps)"]
        COMP["CompositionStateStore<br/>(pede modo Overlay)"]
        FE --> API
        FE --> COMP
    end
    subgraph Decky["Backend Decky (main.py)"]
        BR["Ponte + settings + ciclo de vida"]
    end
    subgraph Daemon["Daemon leve (python3 do sistema, sem janela)"]
        IN["evdev: teclado, mouse, toque"]
        APPS["lista de apps, MRU, ícones, miniaturas"]
        SW["troca de app (BASELAYER)"]
        BT["bluetoothctl"]
    end
    FE <-->|"decky.emit / callable"| BR
    BR <-->|"JSON por linha (socket Unix)"| Daemon
    IN -->|"abrir/navegar/confirmar"| BR
    SW --> GS["Gamescope"]
```

### 4.1 Protocolo da ponte (rascunho)

Daemon → frontend (via `main.py`, `decky.emit`):
`open {mode: alt|sticky|touch}`, `nav {dir|step}`, `confirm`, `cancel`, `alt_released`, `apps {lista com nome, appid, ícone, miniatura(data URI), fechável}`, `thumb {appid, data}`, `bt_state`, `settings_changed`.

Frontend → daemon (`callable`):
`commit(appid)`, `cancel()`, `close_app(appid)` (se não for feito direto por `TerminateApp`), `get_apps()`, `bt_toggle(addr)`, `bt_power(on)`, `set_settings(...)`, `overlay_state(open|closed)` (para o daemon saber quando ignorar/liberar teclas).

Regra: **o evdev continua sendo a fonte da verdade** de teclado (Alt/Tab/Esc/Enter/setas); o DOM cuida de toque, mouse e (Fase 3) controle.

## 5. Ganhos e custos

**Ganhos**
- Abre **sem o *fade* de ~200 ms** e **sem o app falso 777001**.
- **Transparência e blur reais**; tema do Steam/CSS Loader herdado (inclusive temas de vidro).
- Fim das ~500 linhas de anti-roubo de foco.
- **Configurações ao vivo**: hoje cada ajuste **reinicia o daemon** (por isso o debounce de 600 ms nos sliders).
- Rodapé por *push* (bateria, volume, Wi-Fi).
- Navegação por **controle** (Fase 3).
- Menos memória (estimativa 40–60 MB contra 111 MB; **medir na Fase 4**).

**Custos**
- Reescrever ~2.400 linhas de Tk em React.
- Nova ponte daemon ↔ backend ↔ frontend.
- Dependência de API interna do Steam (`CompositionStateStore`) **sem plano B de UI** (decisão 3).

## 6. Riscos e mitigações

| # | Risco | Mitigação |
|---|---|---|
| R1 | **Z-order** com QAM / Menu Principal (janelas separadas) e OSD de volume | Spike S2; fechar o switcher antes de abrir menus (como já é hoje nos botões STEAM/OPTIONS) |
| R2 | **Soft-lock**: overlay aberto e frontend travado/recarregado → pedido de composição vazado | `onDismount` remove o pedido; timer de *failsafe*; Esc via evdev no daemon manda `force_close`; `main.py` detecta queda do frontend |
| R3 | **API interna muda** num update do Steam | Detectar métodos na carga; se faltar, switcher desativa e mostra aviso (sem Tk). Usar `findModuleChild` como o `decky-pip` faz |
| R4 | Teclado dentro do overlay | evdev como fonte da verdade |
| R5 | Miniaturas no frontend | *Data URI* JPEG pequeno via evento; limitação de *direct scanout* (preto) continua |
| R6 | Custo do React no processo do Steam | Montar ao abrir, **desmontar ao fechar**; zero polling quando fechado |
| R7 | Latência de abertura | Spike S5: montar ao abrir vs pré-montado oculto |
| R8 | `steamwebhelper` reinicia | `main.py` reenvia estado; frontend se re-registra |

## 7. Failsafes obrigatórios (não negociáveis)

1. Todo `AddMinimumCompositionStateRequest(2, key)` tem **par garantido** de `Remove…` (função de limpeza idempotente guardada em `window`).
2. `onDismount` do plugin sempre limpa.
3. Timer máximo de sessão (ex.: 120 s) fecha sozinho.
4. O daemon observa `Esc` e `Steam` pelo evdev: se o overlay não confirmar fechamento em 1 s, manda `force_close` (e o backend usa CDP como último recurso para limpar `__agOverlayCleanup`).
5. Ao descarregar/desinstalar o plugin, `main.py` garante que nenhum pedido ficou pendente.

## 8. Spikes de validação (Fase 1)

| # | Teste | Pergunta | Resultado |
|---|---|---|---|
| S1 | Toque + arrastar/scroll no overlay | Rolagem do CEF funciona sem vazar pro jogo? | ☐ |
| S2 | Abrir QAM/Menu/volume com overlay aberto | Quem fica por cima? Convivem? | ☐ |
| S3 | `backdrop-filter: blur` com jogo rodando | Custo de GPU/FPS aceitável? | ☐ |
| S4 | *Data URI* de miniaturas via `decky.emit` | Tamanho/latência com 8–10 apps | ☐ |
| S5 | Pré-montado vs montar ao abrir | Tempo até o 1º quadro | ☐ |
| S6 | Recarregar frontend com overlay aberto | Limpeza e failsafe funcionam? | ☐ |
| S7 | Controle (D-pad/A/B) no overlay | Foco do `@decky/ui` sem brigar com o jogo? | ☐ (só informativo; vira Fase 3) |

**Gate:** S1, S2, S4 e S6 precisam passar para entrar na Fase 2. S3 e S5 definem escolhas de design. S7 não bloqueia.

---

## 9. Passo a passo

Legenda: ☐ pendente · ☑ feito. Cada fase termina com commit(s) na branch `overlay`.

### Fase 0 — Preparação
- ☑ Levantamento completo do projeto e das APIs do Steam.
- ☑ Teste de mockup do Overlay aprovado (29/12).
- ☑ Branch local `overlay` criada a partir de `main` (v0.2.5).
- ☑ Documento registrado em `docs/overlay-migration.md`.
- ☐ Confirmar toolchain: Node 22 via `nvm` + pnpm 9.15.9 (✔ presentes), `gh` autenticado como `Theadrill` (✔).
- ☐ Definir fluxo de deploy em desenvolvimento (cópia para `/home/deck/homebrew/plugins/decky-alt-tab` + reinício do `plugin_loader`; exige `sudo`).
- ☐ Registrar baseline da v0.2.5: RAM/CPU/threads (✔ 111 MB / ~1% / 17) e **tempo de abertura** (a medir).
- ☐ Bump de versão para `0.3.0-dev` em `package.json`/`plugin.json` ao iniciar a Fase 2.

### Fase 1 — Spikes (descartáveis)
- ☐ 1.1 Gerar script de spike reutilizável (extensão do `test_overlay_mockup.py`) com chaves de composição únicas e *cleanup* idempotente.
- ☐ 1.2 Rodar S1 e S2 com jogo aberto; anotar resultado na tabela da Seção 8.
- ☐ 1.3 Rodar S3 (blur) medindo FPS do jogo com e sem overlay.
- ☐ 1.4 Rodar S4 (miniaturas em data URI) e S5 (latência).
- ☐ 1.5 Rodar S6 (recarregar frontend com overlay aberto).
- ☐ 1.6 Rodar S7 (controle) apenas para registrar o comportamento.
- ☐ 1.7 Decidir: montagem (S5), uso de blur (S3), e como lidar com menus (S2). Atualizar este documento.
- ☐ 1.8 **Commit:** `docs: resultados dos spikes do overlay`.

### Fase 2 — Núcleo no Overlay
Entrega: Alt+Tab / Super / gesto abrem o overlay; lista apps reais com ícone e miniatura; navega; troca; fecha app; cancela. **Sem rodapé ainda.**

Ponte e daemon
- ☐ 2.1 Criar `alttab_core.py` (daemon **sem Tk**) extraindo por cópia: X11, evdev, gestos de toque, MRU, `app_info`, ícones, miniaturas, `Session` (máquina de estados), commit/cancel/quick-tap. Sem janela, sem `STEAM_GAME`, sem `REFRONT`, sem supressão de OSD.
- ☐ 2.2 Definir o protocolo JSON-por-linha (Seção 4.1) sobre socket Unix em `DECKY_PLUGIN_RUNTIME_DIR`.
- ☐ 2.3 `main.py`: servidor do socket, reencaminhamento `decky.emit`/`callable`, reconexão, watchdog, settings persistidos (sem env vars), `force_close`.
- ☐ 2.4 Saída das miniaturas/ícones como JPEG/PNG pequeno em base64 (cache por appid; envio incremental via evento `thumb`).
- ☐ 2.5 Remover do núcleo: janela Tk, app falso, `set_baselayer([APPID]+…)`, `mru_thread` anti-roubo, `REFRONT`, supressão de OSD. **Manter** `set_baselayer` para efetivar a troca de app.

Frontend
- ☐ 2.6 Hook `useOverlayComposition` (add/remove de composição `2` + cleanup idempotente + detecção de recurso).
- ☐ 2.7 Componente raiz do overlay registrado via `routerHook.addGlobalComponent`, **montado só quando aberto**.
- ☐ 2.8 UI: layout **thumbs** e **lista**, seleção, hint de título (alt/sticky/touch), estado vazio — fiel ao visual atual, com blur/transparência.
- ☐ 2.9 Interação: toque/mouse/roda, scroll, fechar app em dois toques (`X` → ✓), toque fora cancela.
- ☐ 2.10 Ações: `SetRunningApp` direto no Steam após commit; `TerminateApp` para fechar; limpeza no `onDismount`.
- ☐ 2.11 Failsafes da Seção 7 implementados e testados.

Validação
- ☐ 2.12 Checklist manual: Alt+Tab rápido (quick-tap), Alt+Tab segurando, Super, gesto de borda, botão do meio, Shift+Tab, Esc, 1 app, 0 apps, 10+ apps (scroll), app que fecha durante a sessão.
- ☐ 2.13 **Commits** por bloco (daemon, ponte, frontend, failsafes).

### Fase 3 — Paridade total
- ☐ 3.1 Rodapé: relógio (JS `Date`/`Intl`, PT/EN) + bateria (`RegisterForBatteryStateChanges`).
- ☐ 3.2 Calendário (flyout) em React.
- ☐ 3.3 Volume geral + por app com `SteamClient.System.Audio` e eventos *push*.
- ☐ 3.4 Wi-Fi com `SteamClient.System.Network` (liga/desliga, conectar/desconectar, abrir Settings → Internet).
- ☐ 3.5 Bluetooth: backend Python (`bluetoothctl`) + painel React.
- ☐ 3.6 Botões STEAM / OPTIONS (fecham o switcher e chamam `MenuStore`).
- ☐ 3.7 Temas embutidos (Midnight/Green/Purple/Amber/High contrast) como classes CSS; modo "Steam" herda do CSS Loader; opção "sobrescrever".
- ☐ 3.8 Idiomas PT/EN movidos para o frontend (remove `ALTTAB_LANG`).
- ☐ 3.9 **Configurações ao vivo** (sem reiniciar o daemon): layout, TTL de foto, gesto, zonas, menus, rodapé, tema.
- ☐ 3.10 **Navegação por controle** (D-pad/A/B/Y) com `@decky/ui` (decisão 2).
- ☐ 3.11 Háptico em toques de UI.
- ☐ 3.12 **Remover `alttab_daemon.py` (Tk)** e todo o código morto (decisão 3). Atualizar `main.py`, `package.json` e `README.md`.
- ☐ 3.13 **Commits** por recurso.

### Fase 4 — Polimento e comparação
- ☐ 4.1 Dock/undock, 720p/1080p, resolução do overlay.
- ☐ 4.2 Jogos pesados (Forza, Wine, Chrome): FPS com e sem overlay aberto/fechado.
- ☐ 4.3 Medir RAM/CPU/threads em idle e com overlay aberto; tempo de abertura. Comparar com a baseline da v0.2.5 e registrar aqui.
- ☐ 4.4 Reinício do Steam, *suspend/resume*, reconexão de teclado Bluetooth, hot-plug.
- ☐ 4.5 Revisar mensagens de erro (API indisponível), logs e `README.md` (remover limitação do app falso; documentar overlay).
- ☐ 4.6 Atualizar `decky-alt-tab-pr-draft.md` (limitações mudam; nenhum binário customizado).
- ☐ 4.7 Bump para `0.3.0`, `CHANGELOG`, *tag* e release.
- ☐ 4.8 Decidir o merge da `overlay` na `main`.

---

## 10. Registro de medições

| Métrica | v0.2.5 (baseline) | v0.3.x (overlay) |
|---|---|---|
| RAM do daemon (idle) | 111 MB | _a medir_ |
| Threads | 17 | _a medir_ |
| CPU idle | ~1% | _a medir_ |
| Tempo de abertura | _a medir_ | _a medir_ |
| Impacto de FPS no jogo (aberto) | _a medir_ | _a medir_ |

## 11. Observações de ambiente

- Pasta de documentação do projeto: `docs/` (já existente, com `performance-optimization-plan.md` e `screenshots/`).
- Build do frontend: `. ~/.nvm/nvm.sh && pnpm build` (Node 22.24.0, pnpm 9.15.9).
- Plugin instalado vive em `/home/deck/homebrew/plugins/decky-alt-tab` (pertence a `root`); cópia de desenvolvimento exige `sudo`.
- Dados úteis: `SharedJSContext` no CDP `127.0.0.1:8080`; janela principal do Steam em `DISPLAY=:0` (`steamwebhelper`).
