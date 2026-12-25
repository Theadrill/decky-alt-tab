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

---

### Fase 2 — Pendente (exige decisão de UX)
Foco exclusivo em **`capture_thumb_focused()` (`gamescopectl screenshot`)** para apps direct-scanout (ex.: Forza Horizon 1):
- **Opção A**: capturar periodicamente em background enquanto o app está focado e o cache está próximo de expirar (mantendo a abertura instantânea com cache pronto).
- **Opção B**: abrir instantaneamente com o ícone do jogo e não disparar `gamescopectl screenshot` de forma síncrona no Alt+Tab.
- **Opção C**: manter captura sob demanda, mas com timeout curto ou toggle opcional nas configurações.

---

## 5. Guia Rápido de Troubleshooting Futuro

| Sintoma | Onde verificar primeiro | Fallback / Reversão |
|---|---|---|
| Switcher não lista apps, não troca janela ou `focused_app()` retorna `None` | `_xlib()`, `_x11_get_cardinals()`, `_x11_set_cardinals()`, `_x11_get_window_name()` / `_x11_get_wm_class()` em `alttab_daemon.py` (checar `format=32` `c_ulong` e erro de `XOpenDisplay`) | Todas as funções caem para `xprop()` em exceção; reverter commit do Bloco 1 |
| Uso alto de CPU ocioso ou detecção de roubo de foco falhou | `mru_thread()` (`dpy_mru`, `PropertyChangeMask`, `select.select`) | Reverter bloco do `PropertyChangeMask` para `focused_app()` + `sleep(0.25)` |
| Teclado BT não reconecta ou `Alt` fica "preso" | `evdev_supervisor()` (`AF_NETLINK` proto `15`), `_scan_evdev_devices()`, evento `DEV_DISCONNECT` em `evdev_worker()` | Reverter commit do Bloco 2 |
| Troca rápida dispara switcher ou ignora toque | Empacotamento/desempacotamento 4-tupla `(devname, name, val, ts)` em `ev_queue` e checagem pós-dreno de `120 ms` em `poll_events()` | Confirmar domínio `CLOCK_REALTIME` entre `ev.timestamp()` e `time.time()` |
| OSD de volume nativo da Steam aparece por cima ou não some | `_overlay_worker()` / `_overlay_q` / `_overlay_ref_held` / `_suppress_active` em `alttab_daemon.py` | Checar logs `volume overlay suppressed/unsuppressed`; reverter Bloco 3 |
| Tema ou footer não atualizam ao abrir | `_theme_refresh_running`/`_theme_redraw_needed` e `_footer_refresh_running`/`_footer_redraw_needed` em `poll_events()` | Verificar se `draw(session)` está sendo disparado apenas na thread Tk |
| Miniaturas com cores trocadas ou corrompidas | `class _XImage` e guarda de `byte_order`/`bits_per_pixel`/máscaras em `capture_thumb()` | Forçar fallback para `lib.XGetPixel` |
| Daemon consome RAM extra (~14 MB em `/tmp/_MEI*`) | `env.pop("LD_LIBRARY_PATH", None)` em `main.py` (`_DaemonManager.start`) | Conferir `tr '\0' '\n' < /proc/<PID>/environ \| grep LD_` após restart do plugin |
