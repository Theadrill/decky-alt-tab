export type Locale = "en" | "pt";

const LANG_KEY = "decky-alt-tab-lang-override";

export function clientLocale(): Locale {
  try {
    return (navigator.language || "").toLowerCase().startsWith("pt") ? "pt" : "en";
  } catch {
    return "en";
  }
}

export function storedLocaleOverride(): string {
  try {
    return localStorage.getItem(LANG_KEY) || "auto";
  } catch {
    return "auto";
  }
}

export function saveLocaleOverride(value: string): void {
  try {
    localStorage.setItem(LANG_KEY, value);
  } catch {
    // ignore storage errors
  }
}

export function resolveLocale(override: string): Locale {
  return override === "en" || override === "pt" ? override : clientLocale();
}

export const STR = {
  en: {
    // Overlay
    title: "Switch window",
    hintAlt: "  (release Alt to switch)",
    hintSticky: "  (Enter confirms, Esc cancels)",
    hintTouch: "  (tap an app to switch)",
    empty: "(no windows)",
    closeConfirm: "Confirm close",
    closeApp: "Close app",
    btnSteam: "STEAM",
    btnOptions: "OPTIONS",
    // Flyout panels
    on: "On",
    off: "Off",
    btConnected: "Connected",
    btPaired: "Paired",
    btConnecting: "Connecting…",
    btDisconnecting: "Disconnecting…",
    btNewDevice: "+ Connect new device",
    btNone: "No paired devices",
    volNoApps: "No apps playing audio",
    volBack: "Back",
    wifiSaved: "Saved",
    wifiNone: "No saved networks",
    wifiNew: "+ Search new networks",
    calMonths: [
      "January",
      "February",
      "March",
      "April",
      "May",
      "June",
      "July",
      "August",
      "September",
      "October",
      "November",
      "December",
    ],
    calWd2: ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"],
    calWdFull: [
      "Sunday",
      "Monday",
      "Tuesday",
      "Wednesday",
      "Thursday",
      "Friday",
      "Saturday",
    ],
    wdShort: ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
    monShort: [
      "Jan",
      "Feb",
      "Mar",
      "Apr",
      "May",
      "Jun",
      "Jul",
      "Aug",
      "Sep",
      "Oct",
      "Nov",
      "Dec",
    ],
    // Settings
    overlayUnsupported:
      "Steam Overlay API is unavailable in this Steam client build. The switcher is disabled because no legacy fallback is kept in v0.3+.",
    sectionGestures: "Gestures",
    langLabel: "Language",
    optAuto: "Auto (Steam client)",
    optEn: "English",
    optPt: "Português",
    enableLabel: "Enable Alt+Tab switcher",
    enableDesc:
      "Hold Alt, Tab to cycle, release Alt to switch. Super opens the switcher too.",
    layout: "Layout",
    thumbs: "Thumbnails",
    list: "List",
    photoTimer: "Photo timer per app",
    photoTimerDesc: "Seconds before re-taking an app's thumbnail. 0 = retake every time.",
    footerLabel: "Info bar",
    footerDesc:
      "Shows a fixed bar at the bottom of the screen with the current date/time and the battery level.",
    themeLabel: "Color theme",
    themeDesc:
      "Steam follows the Steam/CSS Loader theme. Built-in themes apply only to this switcher.",
    optSteam: "Steam",
    optMidnight: "Midnight",
    optGreen: "Green",
    optPurple: "Purple",
    optAmber: "Amber",
    optContrast: "High contrast",
    themeOverrideLabel: "Overwrite Steam/CSS Loader styles",
    themeOverrideDesc:
      "Always use the selected theme above, ignoring external theme colors.",
    loading: "Loading backend status…",
    disabled: "Disabled",
    running: (pid: number) => `Running (PID ${pid})`,
    touchSetupDesc:
      "To enable edge gestures on your Deck, we need to install permissions to read the touchscreen and the mouse (so holding the wheel button can open the switcher).\n\nTap the button below to generate the gestures installer, run GestureMode.desktop in Desktop Mode, and follow the instructions. Keep that file — run it again if an update breaks gestures.",
    touchSetupButton: "Create installer",
    touchSetupButtonAgain: "Create installer again",
    touchSetupCreated:
      "To enable edge gestures on your Deck, we need to install permissions to read the touchscreen and the mouse (so holding the wheel button can open the switcher).\n\nInstaller created on the Desktop. Switch to Desktop Mode and run GestureMode.desktop.",
    touchModalTitle: "Create touch-gestures installer?",
    touchModalBody:
      "Touch gestures need a one-time permission to read the touchscreen. Because this plugin runs without administrator access, it cannot install that permission itself in Game Mode.\n\nContinuing only creates GestureMode.desktop on your Desktop — nothing is installed yet.\n\nThen, in Desktop Mode, run that file, follow the instructions in the terminal, and enter your password when asked. When you return to Game Mode, the gestures should work and this notice will disappear.\n\nCancel changes nothing.",
    touchModalOK: "Create installer",
    touchModalCancel: "Cancel",
    notRunning: "Enabled but daemon not running",
    version: "Version",
    dashError: (e: string) => ` — ${e}`,
    switcherGesture: "Switcher gesture",
    switcherGestureDesc:
      "Swipe from the screen edge to open the switcher. Requires the one-time udev rule in the README.",
    optBottom: "Bottom edge",
    optTop: "Top edge",
    optCornerSwipe: "Corner swipe",
    optCornerTap: "Corner tap",
    areaHeight: "Activation area height",
    areaHeightDesc:
      "Height in pixels of the edge/corner area where gestures start. Bigger = easier to trigger.",
    areaWidth: "Activation area width",
    areaWidthDesc:
      "Width in pixels of the centred bottom/top strip where the gesture must start. Wider is easier to hit, but triggers more easily during edge scrolls.",
    menuSwipes: "Steam menu edge swipes",
    menuSwipesDesc:
      "Swipe from the left, top-center or right edge to open the Steam menu, Home or Quick Access.",
  },
  pt: {
    // Overlay
    title: "Alternar janela",
    hintAlt: "  (solte o Alt para trocar)",
    hintSticky: "  (Enter confirma, Esc cancela)",
    hintTouch: "  (toque em um app para trocar)",
    empty: "(nenhuma janela)",
    closeConfirm: "Confirmar fechamento",
    closeApp: "Fechar app",
    btnSteam: "STEAM",
    btnOptions: "OPTIONS",
    // Flyout panels
    on: "Ligado",
    off: "Desligado",
    btConnected: "Conectado",
    btPaired: "Pareado",
    btConnecting: "Conectando…",
    btDisconnecting: "Desconectando…",
    btNewDevice: "+ Conectar novo dispositivo",
    btNone: "Nenhum dispositivo pareado",
    volNoApps: "Nenhum app tocando áudio",
    volBack: "Voltar",
    wifiSaved: "Salva",
    wifiNone: "Nenhuma rede salva",
    wifiNew: "+ Procurar novas redes",
    calMonths: [
      "Janeiro",
      "Fevereiro",
      "Março",
      "Abril",
      "Maio",
      "Junho",
      "Julho",
      "Agosto",
      "Setembro",
      "Outubro",
      "Novembro",
      "Dezembro",
    ],
    calWd2: ["Dom", "Seg", "Ter", "Qua", "Qui", "Sex", "Sáb"],
    calWdFull: [
      "domingo",
      "segunda-feira",
      "terça-feira",
      "quarta-feira",
      "quinta-feira",
      "sexta-feira",
      "sábado",
    ],
    wdShort: ["dom", "seg", "ter", "qua", "qui", "sex", "sáb"],
    monShort: [
      "jan",
      "fev",
      "mar",
      "abr",
      "mai",
      "jun",
      "jul",
      "ago",
      "set",
      "out",
      "nov",
      "dez",
    ],
    // Settings
    overlayUnsupported:
      "A API do Overlay do Steam não está disponível nesta versão do cliente Steam. O switcher fica desativado porque o fallback legado foi removido na v0.3+.",
    sectionGestures: "Gestos",
    langLabel: "Idioma",
    optAuto: "Automático (cliente Steam)",
    optEn: "English",
    optPt: "Português",
    enableLabel: "Ativar o Alt+Tab Switcher",
    enableDesc:
      "Segure o Alt, Tab para alternar, solte o Alt para trocar. O Super também abre o switcher.",
    layout: "Layout",
    thumbs: "Miniaturas",
    list: "Lista",
    photoTimer: "Timer da foto por app",
    photoTimerDesc: "Segundos até tirar uma nova foto do app. 0 = tirar toda vez.",
    footerLabel: "Barra de informações",
    footerDesc:
      "Mostra uma barra fixa na parte inferior da tela com a data/hora atual e o nível de bateria.",
    themeLabel: "Tema de cores",
    themeDesc:
      "Steam segue o tema da Steam/CSS Loader. Temas próprios valem só pra este switcher.",
    optSteam: "Steam",
    optMidnight: "Meia-noite",
    optGreen: "Verde",
    optPurple: "Roxo",
    optAmber: "Âmbar",
    optContrast: "Alto contraste",
    themeOverrideLabel: "Sobrescrever estilos da Steam/CSS Loader",
    themeOverrideDesc:
      "Ignora as cores do tema externo e usa sempre o tema selecionado acima.",
    loading: "Carregando status do backend…",
    disabled: "Desativado",
    running: (pid: number) => `Rodando (PID ${pid})`,
    touchSetupDesc:
      "Para ativar os gestos das bordas do seu Deck, precisamos instalar permissões de acesso à tela do Deck e ao mouse (para abrir o switcher segurando o botão da roda do mouse).\n\nToque no botão abaixo para gerar o instalador dos gestos, execute o arquivo GestureMode.desktop no Modo Desktop e siga as instruções. Mantenha esse arquivo — execute de novo se uma atualização quebrar os gestos.",
    touchSetupButton: "Gerar instalador",
    touchSetupButtonAgain: "Gerar instalador novamente",
    touchSetupCreated:
      "Para ativar os gestos das bordas do seu Deck, precisamos instalar permissões de acesso à tela do Deck e ao mouse (para abrir o switcher segurando o botão da roda do mouse).\n\nInstalador criado na Área de Trabalho. Mude para o Modo Desktop e execute o GestureMode.desktop.",
    touchModalTitle: "Criar instalador dos gestos de toque?",
    touchModalBody:
      "Os gestos de toque precisam de uma permissão única para ler a tela sensível ao toque. Como o plugin roda sem acesso de administrador, ele não pode instalar essa permissão sozinho no Game Mode.\n\nSe você continuar, vamos apenas criar o arquivo GestureMode.desktop na sua Área de Trabalho. Nada será instalado agora.\n\nDepois, no Modo Desktop, abra esse arquivo, siga as instruções no terminal e digite sua senha quando for pedida. Ao voltar ao Game Mode, os gestos devem funcionar e este aviso some.\n\nCancelar não altera nada.",
    touchModalOK: "Criar instalador",
    touchModalCancel: "Cancelar",
    notRunning: "Ativado, mas o daemon não está rodando",
    version: "Versão",
    dashError: (e: string) => ` — ${e}`,
    switcherGesture: "Gesto do switcher",
    switcherGestureDesc:
      "Arraste da borda da tela para abrir o switcher. Precisa da regra udev única do README.",
    optBottom: "Borda inferior",
    optTop: "Borda superior",
    optCornerSwipe: "Canto: arrastar",
    optCornerTap: "Canto: tocar",
    areaHeight: "Altura da área de acionamento",
    areaHeightDesc:
      "Altura em pixels da área de borda/canto onde os gestos nascem. Maior = mais fácil de acionar.",
    areaWidth: "Largura da área de ativação",
    areaWidthDesc:
      "Largura em pixels da faixa central inferior/superior onde o gesto precisa começar. Mais larga é mais fácil de acertar, mas dispara mais em roladas a partir da borda.",
    menuSwipes: "Gestos de borda pros menus Steam",
    menuSwipesDesc:
      "Arraste da esquerda, do topo ou da direita para abrir o menu Steam, o Início ou o Acesso Rápido.",
  },
} as const;
