# Alt+Tab Switcher — Relatório de Investigação de Performance e Plano de Otimização (2 Fases)

Data da investigação: **24/12/2026**  
Ambiente medido: **SteamOS Stable (Game Mode / gamescope)**, carga pesada com **Forza Horizon 1 (`pinyon_shift`, appid `3120781144`) + Wine/CrBrowser (`306130`) + Chrome/YouTube (`2895711368`)** rodando simultaneamente.  
Daemon analisado: `alttab_daemon.py` (PID `815846`, código `v0.2.4` / `0ff4609`), backend `main.py` (PID `815844`).

> Este documento registra causas raiz **comprovadas por medição ao vivo e logs**, o objetivo realista de engenharia, o plano em duas fases e um guia de diagnóstico rápido para futuras regressões.

---

## 1. Resumo do Problema

Sob carga pesada (jogo AAA + navegador com vídeo), o usuário relatou:
1. Sensação de **"sono profundo"**: após ficar algum tempo sem abrir o switcher, era preciso apertar Alt+Tab **várias vezes** até o switcher aparecer.
2. **Lag extremo** ao abrir e usar o switcher, e até a **troca rápida** (quick-tap) ficava lenta ou abria o switcher completo por engano.
3. Depois que o plugin "acordava", a responsividade melhorava temporariamente.

---

## 2. Objetivo e Limites Realistas

### O que queremos atingir
- **Troca rápida determinística** em poucos milissegundos (sem `fork()`/`exec()`, e imune a engasgos momentâneos da thread Tk).
- **Reconexão instantânea do teclado Bluetooth** (<5 ms após o kernel recriar `/dev/input/event*`), sem janela cega de 0–5 s.
- **Abertura e fechamento do switcher sem travar a thread Tk** em CDP, `xprop`, `bluetoothctl`, `nmcli` ou `wpctl`.
- **~0% de CPU e 0 `fork()`/hora** enquanto o usuário está apenas jogando (sem abrir o switcher).
- **Menor pegada de RAM/swap** do processo do daemon (~14 MB a menos só eliminando bibliotecas duplicadas do PyInstaller).

### Limites reais no SteamOS sem root (honestidade de engenharia)
Verificado em `/proc/815846/limits`:
- `Max locked memory = 8 MB` (não é possível usar `mlockall()` para travar o daemon de 33+ MB na RAM).
- `Max nice priority = 0` (não é possível subir prioridade para `nice -10` sem root).
- Com jogo + Chrome consumindo >10 GiB de RAM e lotando 100% do `zram0` (7.2 GiB) + swap em disco, o kernel ainda pode paginar páginas frias do processo. As otimizações abaixo minimizam o **número de páginas frias** e mantêm o caminho da troca rápida restrito a pouquíssimas páginas quentes (sem tocar em Tk, PNG, CDP ou `fork()`).

---

## 3. Evidências Medidas ao Vivo (24/12/2026)

### 3.1 Pressão do sistema e do processo
- **RAM**: `10 GiB / 14 GiB` usados (`4.3 GiB` disponíveis).
- **Swap**: `/dev/zram0` **100% cheio (`7.2G / 7.2G`)** + `/home/swapfile` com **`141.9 MiB` em disco**.
- **CPU**: `load average: 4.81, 5.67, 6.46`, `/proc/pressure/cpu some avg10=17.93%`.
  - `pinyon_shift`: `199%` CPU; `CrBrowserMain`: `52.6%`; `wineserver`: `20.0%`; Chrome: `~29%` somados.
- **`foreground_booster` descartado**: pesos de cgroup de `system.slice`, `user.slice`, `user-1000.slice`, Forza e Wine estavam todos em `weight=100`.
- **Daemon `alttab_daemon.py` (PID `815846`)**:
  - `VmRSS = 33.4 MB`, **`Swap = 37.0 MB` (`SwapPss = 25.4 MB`)**, **`majflt = 3.189`** (`60.5 MB` lidos do disco/swap), `cminflt = 6.196.357`.
  - `121.6 s` de CPU executada + `15.7 s` esperando na fila em ~2h40 de execução.
  - **`LD_LIBRARY_PATH=/tmp/_MEI00057380IMkpx5`** herdado do PyInstaller do Decky Loader, forçando o `/usr/bin/python3` do sistema a mapear cópias privadas em tmpfs/swap (~14 MB):
    - `libcrypto.so.3` (6.5 MB swap)
    - `libpython3.14.so.1.0` (2.0 MB RSS + 4.0 MB swap)
    - `libssl.so.3` (1.1 MB swap)
    - `libzstd.so.1` (0.7 MB swap)

### 3.2 Teclado Bluetooth dormindo + janela cega de 5 segundos
- **`114` ocorrências** de `evdev loop end [Errno 19] No such device` em `alttab-daemon.log`.
- `evdev_supervisor()` em `alttab_daemon.py` fazia `time.sleep(5)` entre varreduras: quando o teclado BT acordava e o kernel recriava `/dev/input/event*`, o daemon ficava **de 0 a 5 segundos surdo**, frequentemente reabrindo o teclado apenas quando `TAB 0` / `LALT 0` já estavam sendo soltos.
- Teste ao vivo confirmou que `socket(AF_NETLINK, SOCK_DGRAM, 15)` (`NETLINK_KOBJECT_UEVENT`) faz `bind((0, 1))` com sucesso como usuário `deck` sem root.

### 3.3 Latências medidas ao vivo no caminho crítico (thread Tk)

| Operação | Medido | Alternativa / Causa | Onde fica |
|---|---:|---|---|
| Cadeia `xprop` (12 subprocessos `fork+exec` para 4 apps) | **92.5 ms** | **`0.30 ms`** via `libX11` direto (**308× mais rápido**) | `alttab_daemon.py`: `xprop`, `read_cardinal_root`, `set_baselayer`, `app_info` |
| CDP síncrono na abertura (`suppress_volume_overlay` + `fetch_theme_palette`) | **62.6 + 29.9 = 92.5 ms** | Bloqueava o primeiro paint (piora se `steamwebhelper` estiver em swap) | `alttab_daemon.py`: `suppress_volume_overlay`, `fetch_theme_palette` |
| `unsuppress_volume_overlay` síncrono no fechamento | **~60+ ms** | Rodava **antes** de `set_baselayer` em `end_session` | `alttab_daemon.py`: `end_session`, `unsuppress_volume_overlay` |
| `XGetImage` + 21.344 chamadas `XGetPixel` em Python (3 apps) | **77.3 + 90.9 + 100.1 = 268 ms** | Loop Python por pixel (`~46–60 ms`/janela); Forza vem preto e é descartado | `alttab_daemon.py`: `capture_thumb` |
| `capture_thumb_focused` (`gamescopectl screenshot` + poll 50 ms + decode PNG Tk) | **1.500–3.300+ ms** | Provado no log: `alt+tab tap 3276ms` (soltou Alt antes do `session start`) | `alttab_daemon.py`: `capture_thumb_focused` (**reservado para Fase 2**) |
| `_footer_refresh_pending` (3× `bluetoothctl` + 2× `nmcli` + 1× `wpctl`) | **210.7 ms** | `41.5+30.7+37.6+27.8+40.7+31.9 ms` rodando síncrono na thread Tk | `alttab_daemon.py`: `poll_events`, `_bt_state`, `_wifi_state`, `refresh_volume` |
| `mru_thread` em background (polling 250 ms via `xprop`) | **14.400 forks/h** | **6,2 milhões** de `cminflt` e ~2% CPU contínuo mesmo ocioso | `alttab_daemon.py`: `mru_thread` |

### 3.4 Bugs na troca rápida (quick-tap)
1. **5 `fork+exec` de `xprop` em série**: `focused_app()` no `TAB 1` + `focused_app()` + `focusable_apps()` + `GAMESCOPECTRL_BASELAYER_APPID` + `set_baselayer()` em `_direct_commit_prev()`.
2. **Falso disparo do switcher completo**: o timer de `120 ms` em `poll_events()` usava `time.time()` da thread Tk em vez do timestamp real do evento `evdev`. Quando o Tk atrasava >120 ms entre `TAB 1` e `LALT 0`, abria o `Session()` inteiro mesmo com o usuário já tendo soltado `Alt` (confirmado no log: `alt+tab tap 1759ms` com 100% cache hit).

---

## 4. Plano de Implementação em Duas Fases

### Fase 1 — Sem mexer em `capture_thumb_focused` (baixo risco, ganho imediato)

#### Bloco 1 — Ambiente limpo + `libX11` direto + `mru_thread` orientado a eventos
- **`main.py` (`_DaemonManager.start`)**: remover `LD_LIBRARY_PATH` e `LD_PRELOAD` do `env` ao lançar `/usr/bin/python3` (~14 MB a menos em tmpfs/swap). *(Entra em vigor na próxima recarga do plugin/backend.)*
- **`alttab_daemon.py`**:
  - Camada compartilhada `_xlib()` com `XInitThreads()` chamado **uma vez** antes de qualquer `XOpenDisplay()`, error handler mantido em variável global (`_X11_ERR_HANDLER`) e cache de `Atom` por display.
  - Conexões `Display*` separadas com locks próprios (`_dpy0` + `_dpy0_lock` para `:0`; `_dpy1` + `_dpy1_lock` para `:1`).
  - Substituir `read_cardinal_root()`, `set_baselayer()` e leitura de `_NET_WM_NAME`/`WM_CLASS` em `app_info()` por `XGetWindowProperty`/`XChangeProperty` direto (`c_ulong` em x86_64 para `format=32`, máscara `& 0xFFFFFFFF`), mantendo `xprop()` como fallback automático.
  - `mru_thread()` usa `Display*` dedicado em `:0` com `XSelectInput(..., PropertyChangeMask)` + `select.select()` (`timeout=0.25s` com `session` aberto para checagem de roubo de foco, `5.0s` quando ocioso) e fallback para `focused_app()` + `sleep(0.25)` se o display falhar.

#### Bloco 2 — Reconexão instantânea do teclado BT (`AF_NETLINK`) + quick-tap com timestamp do kernel
- **`alttab_daemon.py`**:
  - Extrair `_scan_evdev_devices(seen)` (mantendo a detecção de teclado/mouse) e trocar o `time.sleep(5)` do `evdev_supervisor()` por escuta `AF_NETLINK` (`NETLINK_KOBJECT_UEVENT`, proto `15`), reagindo a `SUBSYSTEM=input` com `ACTION=add`/`change` em <5 ms (com drenagem de rajada e rescan de segurança a cada 30 s; fallback para `sleep(2)` se `AF_NETLINK` falhar).
  - Ao encerrar `evdev_worker` no `finally`, enfileirar `(dev_name, 'DEV_DISCONNECT', 0, time.time())` para remover `dev_name` de `alt_devices`/`shift_devices` e evitar `alt_down` preso após desconexão BT.
  - Atualizar todas as inserções em `ev_queue` para 4-tuplas `(devname, name, val, ts)` usando `ev.timestamp()` (tempo real do kernel em segundos `CLOCK_REALTIME`).
  - Em `poll_events()`, drenar toda a fila antes de avaliar o timeout de `120 ms` e calcular o delta da troca rápida como `(ts - _pending_tap_at) * 1000`.

#### Bloco 3 — CDP/footer/tema assíncronos + cache em memória de `PhotoImage` + `XImage` direto
- **`alttab_daemon.py`**:
  - **Overlay de volume FIFO em background**: `_overlay_worker()` processa `'suppress'`/`'unsuppress'` em ordem estrita via `_overlay_q` (impede inversão de refcount em aberturas rápidas). Em `end_session()`, executar `set_baselayer()` (`commit()`/`cancel()`) **antes** de enfileirar `'unsuppress'`.
  - **Paleta de tema não bloqueante**: `fetch_theme_palette()` devolve na hora o cache (`_PALETTE_CACHE['pal']`, preset ou default) e dispara refresh CDP em background; se mudar, sinaliza `_theme_redraw_needed = True` para o `poll_events()` atualizar na thread Tk. Disparar também um aquecimento inicial no startup.
  - **Footer assíncrono**: `_footer_refresh_pending` dispara uma única thread de fundo (`_bt_state(force=True)`, `_wifi_state(force=True)`, `refresh_volume(force=True)`) e sinaliza `_footer_redraw_needed = True` para redesenho na thread Tk.
  - **Cache em memória de `tk.PhotoImage`**: `_IMG_CACHE` limitado (máx. 64 entradas, FIFO/LRU simples) chaveado por `(path, mtime, target)` em `load_icon_image` e `(cache_path, mtime)` em `capture_thumb`, acessado **exclusivamente** na thread Tk.
  - **Amostragem rápida de `XImage`**: definir `class _XImage(ctypes.Structure)` para x86_64 e ler o buffer uma única vez via `ctypes.string_at(c.data, c.bytes_per_line * h)` quando `byte_order == 0`, `bits_per_pixel == 32` e máscaras `0xff0000/0xff00/0xff` (com `any(pixels)` em C para detecção de quadro preto); manter o loop `XGetPixel` como fallback para outros formatos.
  - **`capture_thumb_focused()` permanece INTACTO** nesta fase.

#### Bloco 4 — Validação isolada (sem interromper jogo ou UI)
- `python3 -m py_compile main.py alttab_daemon.py`.
- Comparação read-only de `libX11` vs `xprop` nas propriedades de `:0` e `:1`.
- Teste unitário de `AF_NETLINK` + quick-tap com atraso simulado de 250 ms na thread Tk + `DEV_DISCONNECT`.
- Comparação byte-a-byte do sampler `_XImage` direto vs `XGetPixel` em janela real não preta + benchmark de tempo.
- Teste unitário da fila FIFO `_overlay_worker` (`suppress` seguido imediatamente de `unsuppress`).
- Deploy ao vivo somente após autorização do usuário (sincronizar `alttab_daemon.py` + `SIGTERM` apenas no daemon; `main.py` entra na próxima recarga do plugin).

#### Resultados reais da Fase 1 (1h e 17h30 em uso real — 24–25/12/2026)
- **Page faults de subprocessos filhos (`cminflt`)**: `6.196.357 → 63.141` (**98× menos** em 1h).
- **Major page faults de swap (`majflt`)**: `3.189 → 128` (**25× menos** em 1h).
- **`evdev_supervisor()` (`AF_NETLINK`)**: `0.0%` CPU (`00:00:00` tanto em 1h quanto em 17h30).
- **Trocas rápidas**: `56 ms`, `60 ms`, `89 ms`, `103 ms` limpas, sem falso disparo de `Session()`.
- **Estabilidade em 17h30 contínuas** (`PID 899774`): sem crash, sem órfão, `11` threads e `16` FDs abertos (sem vazamento).
- **Achados da auditoria de QA da Fase 1 (recomendado corrigir antes da Fase 2)**:
  1. **Falso `focus stolen` na abertura** (`14×` registrados no log após a Fase 1): o `PropertyNotify` no `mru_thread` acorda imediatamente após `set_baselayer()`, antes do gamescope atualizar `GAMESCOPE_FOCUSED_APP` para `777001`, marcando `_focus_stolen = True` indevidamente durante a transição.
  2. **`XInitThreads()` chamado depois de `tk.Tk()`**: `_xlib()` só executa na primeira chamada X11 (após `root = _make_root()`), em vez de antes de abrir a primeira conexão X11 da janela Tk.
  3. **`_IMG_CACHE` acumulando cópias antigas**: a chave inclui `mtime` (`(path, mtime, target)` / `(cache_path, mtime)`). A cada renovação do arquivo de thumb, uma nova entrada é adicionada em vez de sobrescrever a entrada antiga do mesmo caminho — podendo preencher os 64 slots com versões velhas dos mesmos apps e expulsar ícones.
  4. **Corrida sem lock em `_overlay_worker` / `_overlay_do_unsuppress(sync=True)`**: no shutdown, duas threads podem acessar `_overlay_ref_held` simultaneamente.
  5. **Corrida em `refresh_volume(force=True)`**: leitura disparada em background logo ao abrir pode retornar depois que o usuário começou a arrastar o volume e sobrescrever o valor local por um instante.
  6. **Grupo `AF_NETLINK`**: atualmente escuta grupo `1` (`KERNEL`); mudar para grupo `2` (`UDEV`, já validado sem root) garante que o evento chegue após o udev aplicar as permissões do grupo `deck`.
  7. **Faxina menor**: limpar `_pending_tap_at` em `DEV_DISCONNECT` e remover a cache duplicada `_X11` em favor de `_DPY[':1']` (com reconexão segura).

---

### Fase 2 — Pendente (exige decisão de UX)
Foco exclusivo em **`capture_thumb_focused()` (`gamescopectl screenshot`)** para apps direct-scanout (ex.: Forza Horizon 1) e dois ganhos complementares medidos após 1h de uso real.

#### Restrição física e bug adicional observado
- Jogos Vulkan/Proton em *direct scanout* vêm **100% pretos** no `XGetImage`; o único modo de capturar o frame real é `gamescopectl screenshot`, que fotografa **o que está visível na tela** (portanto não pode rodar depois que o switcher aparece por cima).
- No log de 1h pós-Fase 1, o app `306130` registrou **`focused capture black, skipping 306130` duas vezes seguidas**: `capture_thumb_focused()` não guarda cooldown quando falha ou retorna preto, repetindo o `gamescopectl screenshot` completo em toda abertura. Além disso, o PNG 1280×800 é decodificado via `tk.PhotoImage`, inflando a heap do Tcl/Tk.

#### Opções de design para `capture_thumb_focused()`
- **Opção 1 (Recomendada) — Captura oportunística em background (0 ms na abertura)**:
  - No Alt+Tab, **nunca** chama `gamescopectl screenshot`: abre imediatamente usando a última miniatura em cache (mesmo vencida) ou o ícone do jogo.
  - Em thread de fundo enquanto o usuário está no jogo (`session is None`): captura apenas quando o app focado já está há `≥ 3 s` na tela (evita telas pretas de transição), já foi identificado como direct-scanout ou está com cache vencido (`THUMB_TTL`, piso mínimo `≥ 30 s` mesmo se `thumb_ttl = 0`), e respeitando cooldown de `~30 s` quando vier preto/falhar.
  - Converte e redimensiona fora do Tk via `GdkPixbuf.Pixbuf.new_from_file_at_scale(..., 184, 116, True)` (já presente no SteamOS e usado nos ícones) → zero trabalho de PNG na thread Tk e menor uso da heap Tcl/Tk.
  - *Trade-off*: mantém preview de jogos direct-scanout; roda `gamescopectl` 1× por `THUMB_TTL` durante o jogo (possível micro-stutter de 1 frame a cada 5 min em jogos pesados).
- **Opção 2 — Desligar `gamescopectl screenshot` (só `XGetImage` + ícone)**:
  - Remove `capture_thumb_focused()`. Jogos direct-scanout usam sempre o ícone no card; apps compositados (Chrome, launchers) seguem com miniatura ao vivo via `XGetImage` (`~8 ms`).
  - *Trade-off*: `0 ms` na abertura e zero micro-stutter no gameplay, ao custo de não mostrar miniatura ao vivo de jogos direct-scanout.
- **Descartado — `gamescopectl` síncrono com timeout curto (ex.: 300 ms)**: sob carga pesada ele leva `> 500 ms–2 s`, então trava a abertura e ainda falha por timeout sem imagem.

#### Pontos extras planejados para a Fase 2 (independentes da escolha acima)
1. **Filtro de `XPropertyEvent.atom == focused_atom` no `mru_thread`**: em 1h real o `mru_thread` ainda usou `0.4%` CPU (`16 s` em 1h; `1m45s` em 17h30) porque o gamescope altera outras propriedades na root `:0` (FPS, cursor, etc.) e acordava a thread à toa. Filtrar pelo `focused_atom` derruba o custo para `~0.0%` e ajuda a eliminar acordadas espúrias.
2. ***Stale-while-revalidate* também no `XGetImage` (apps compositados)**: quando a miniatura em cache de um app compositado vencer o `THUMB_TTL`, abrir imediatamente exibindo o thumb antigo e atualizar via `XGetImage` em background logo em seguida — abertura 100% livre de captura síncrona mesmo quando todos os caches expiram juntos.

---

## 5. Guia Rápido de Troubleshooting Futuro

| Sintoma | Onde verificar primeiro | Fallback / Reversão |
|---|---|---|
| Switcher não lista apps, não troca janela ou `focused_app()` retorna `None` | `_xlib()`, `_x11_get_cardinals()`, `_x11_set_cardinals()`, `_x11_get_window_name()` / `_x11_get_wm_class()` em `alttab_daemon.py` (checar `format=32` `c_ulong` e erro de `XOpenDisplay`) | Todas as funções caem para `xprop()` em exceção; reverter commit do Bloco 1 |
| Uso alto de CPU ocioso ou detecção de roubo de foco falhou / falso `focus stolen` na abertura | `mru_thread()` (`dpy_mru`, `PropertyChangeMask`, filtro `focused_atom`, `select.select`) | Reverter bloco do `PropertyChangeMask` para `focused_app()` + `sleep(0.25)` |
| Crash aleatório raro de Xlib/Tk com múltiplas threads | Ordem de `_xlib()` / `XInitThreads()` em relação a `root = _make_root()` (`tk.Tk()`) | Mover chamada de `XInitThreads()` para antes de `tk.Tk()` |
| Teclado BT não reconecta ou `Alt` fica "preso" | `evdev_supervisor()` (`AF_NETLINK` proto `15`, grupo `1` vs `2` `UDEV`), `_scan_evdev_devices()`, evento `DEV_DISCONNECT` em `evdev_worker()` | Reverter commit do Bloco 2 |
| Troca rápida dispara switcher ou ignora toque | Empacotamento/desempacotamento 4-tupla `(devname, name, val, ts)` em `ev_queue`, checagem pós-dreno de `120 ms` em `poll_events()` e limpeza de `_pending_tap_at` em `DEV_DISCONNECT` | Confirmar domínio `CLOCK_REALTIME` entre `ev.timestamp()` e `time.time()` |
| OSD de volume nativo da Steam aparece por cima ou não some | `_overlay_worker()` / `_overlay_q` / `_overlay_ref_held` / `_suppress_active` (lock no caminho `sync=True`) em `alttab_daemon.py` | Checar logs `volume overlay suppressed/unsuppressed`; reverter Bloco 3 |
| Tema, footer ou slider de volume pulam/não atualizam ao abrir | `_theme_refresh_running`/`_theme_redraw_needed`, `_footer_refresh_running`/`_footer_redraw_needed` e corrida em `refresh_volume(force=True)` | Verificar se `draw(session)` roda apenas na thread Tk e se leitura antiga não sobrescreve drag |
| Memória cresce ou ícones somem do cache | `_IMG_CACHE` (usar chave estável por caminho e guardar `mtime` no valor, não na chave) | Reverter para `tk.PhotoImage(file=...)` direto |
| Miniaturas com cores trocadas ou corrompidas | `class _XImage` e guarda de `byte_order`/`bits_per_pixel`/máscaras em `capture_thumb()` | Forçar fallback para `lib.XGetPixel` |
| Captura de app direct-scanout fica lenta ou repete erro `black` | `capture_thumb_focused()` (`gamescopectl screenshot`, cooldown de falha/preto) | Desativar captura focada (Opção 2) ou mover para background (Opção 1) |
| Daemon consome RAM extra (~14 MB em `/tmp/_MEI*`) | `env.pop("LD_LIBRARY_PATH", None)` em `main.py` (`_DaemonManager.start`) | Conferir `tr '\0' '\n' < /proc/<PID>/environ \| grep LD_` após restart do plugin |
