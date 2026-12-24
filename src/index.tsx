import { definePlugin, callable } from "@decky/api";
import { ButtonItem, ConfirmModal, DropdownItem, PanelSection, PanelSectionRow, SliderField, ToggleField, showModal } from "@decky/ui";
import { useEffect, useRef, useState } from "react";
import { FaExchangeAlt } from "react-icons/fa";

interface Status {
  enabled: boolean;
  version: string;
  running: boolean;
  pid: number;
  layout: string;
  thumb_ttl: number;
  gesture: string;
  zone_px: number;
  zone_w_px: number;
  menu_gestures: boolean;
  footer: boolean;
  theme: string;
  theme_override: boolean;
  lang: string;
  touch_ok: boolean;
  touch_installer: boolean;
  error: string;
}

const getStatus = callable<[], Status>("get_status");
const setEnabled = callable<[enabled: boolean], Status>("set_enabled");
const setSettings = callable<[layout: string, thumb_ttl: number, gesture: string, zone_px: number, menu_gestures: boolean, lang: string, footer: boolean, theme: string, theme_override: boolean, zone_w_px: number], Status>("set_settings");
const createTouchInstaller = callable<[], Status>("create_touch_installer");

// Locale: en-US (default) or pt-BR, from the Steam client's language
// as seen by the SharedJSContext (navigator.language, e.g. "pt-BR").
// The settings panel can override it per plugin (stored in localStorage),
// so the UI language can be changed without restarting the Steam client.
type Locale = "en" | "pt";
const LANG_KEY = "decky-alt-tab-lang-override";
function clientLocale(): Locale {
  try {
    return (navigator.language || "").toLowerCase().startsWith("pt") ? "pt" : "en";
  } catch {
    return "en";
  }
}
function storedOverride(): string {
  try {
    return localStorage.getItem(LANG_KEY) || "auto";
  } catch {
    return "auto";
  }
}
const STR = {
  en: {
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
    footerDesc: "Shows a fixed bar at the bottom of the screen with the current date/time and the battery level.",
    themeLabel: "Color theme",
    themeDesc: "Steam follows the Steam/CSS Loader theme. Built-in themes apply only to this switcher.",
    optSteam: "Steam",
    optMidnight: "Midnight",
    optGreen: "Green",
    optPurple: "Purple",
    optAmber: "Amber",
    optContrast: "High contrast",
    themeOverrideLabel: "Overwrite Steam/CSS Loader styles",
    themeOverrideDesc: "Always use the selected theme above, ignoring external theme colors.",
    loading: "Loading backend status…",
    disabled: "Disabled",
    running: (pid: number) => `Running (PID ${pid})`,
    touchSetupDesc: "To enable edge gestures on your Deck, we need to install permissions to read the touchscreen and the mouse (so holding the wheel button can open the switcher).\n\nTap the button below to generate the gestures installer, run GestureMode.desktop in Desktop Mode, and follow the instructions. Keep that file — run it again if an update breaks gestures.",
    touchSetupButton: "Create installer",
    touchSetupButtonAgain: "Create installer again",
    touchSetupCreated: "To enable edge gestures on your Deck, we need to install permissions to read the touchscreen and the mouse (so holding the wheel button can open the switcher).\n\nInstaller created on the Desktop. Switch to Desktop Mode and run GestureMode.desktop.",
    touchModalTitle: "Create touch-gestures installer?",
    touchModalBody: "Touch gestures need a one-time permission to read the touchscreen. Because this plugin runs without administrator access, it cannot install that permission itself in Game Mode.\n\nContinuing only creates GestureMode.desktop on your Desktop — nothing is installed yet.\n\nThen, in Desktop Mode, run that file, follow the instructions in the terminal, and enter your password when asked. When you return to Game Mode, the gestures should work and this notice will disappear.\n\nCancel changes nothing.",
    touchModalOK: "Create installer",
    touchModalCancel: "Cancel",
    notRunning: "Enabled but daemon not running",
    version: "Version",
    lastError: (e: string) => ` (last error: ${e})`,
    dashError: (e: string) => ` — ${e}`,
    switcherGesture: "Switcher gesture",
    switcherGestureDesc:
      "Swipe from the screen edge to open the switcher. Requires the one-time udev rule in the README.",
    optBottom: "Bottom edge",
    optTop: "Top edge",
    optCornerSwipe: "Corner swipe",
    optCornerTap: "Corner tap",
    off: "Off",
    areaHeight: "Activation area height",
    areaHeightDesc: "Height in pixels of the edge/corner area where gestures start. Bigger = easier to trigger.",
    areaWidth: "Activation area width",
    areaWidthDesc: "Width in pixels of the centred bottom/top strip where the gesture must start. Wider is easier to hit, but triggers more easily during edge scrolls.",
    menuSwipes: "Steam menu edge swipes",
    menuSwipesDesc:
      "Swipe from the left, top-center or right edge to open the Steam menu, Home or Quick Access.",
  },
  pt: {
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
    footerDesc: "Mostra uma barra fixa na parte inferior da tela com a data/hora atual e o nível de bateria.",
    themeLabel: "Tema de cores",
    themeDesc: "Steam segue o tema da Steam/CSS Loader. Temas próprios valem só pra este switcher.",
    optSteam: "Steam",
    optMidnight: "Meia-noite",
    optGreen: "Verde",
    optPurple: "Roxo",
    optAmber: "Âmbar",
    optContrast: "Alto contraste",
    themeOverrideLabel: "Sobrescrever estilos da Steam/CSS Loader",
    themeOverrideDesc: "Ignora as cores do tema externo e usa sempre o tema selecionado acima.",
    loading: "Carregando status do backend…",
    disabled: "Desativado",
    running: (pid: number) => `Rodando (PID ${pid})`,
    touchSetupDesc: "Para ativar os gestos das bordas do seu Deck, precisamos instalar permissões de acesso à tela do Deck e ao mouse (para abrir o switcher segurando o botão da roda do mouse).\n\nToque no botão abaixo para gerar o instalador dos gestos, execute o arquivo GestureMode.desktop no Modo Desktop e siga as instruções. Mantenha esse arquivo — execute de novo se uma atualização quebrar os gestos.",
    touchSetupButton: "Gerar instalador",
    touchSetupButtonAgain: "Gerar instalador novamente",
    touchSetupCreated: "Para ativar os gestos das bordas do seu Deck, precisamos instalar permissões de acesso à tela do Deck e ao mouse (para abrir o switcher segurando o botão da roda do mouse).\n\nInstalador criado na Área de Trabalho. Mude para o Modo Desktop e execute o GestureMode.desktop.",
    touchModalTitle: "Criar instalador dos gestos de toque?",
    touchModalBody: "Os gestos de toque precisam de uma permissão única para ler a tela sensível ao toque. Como o plugin roda sem acesso de administrador, ele não pode instalar essa permissão sozinho no Game Mode.\n\nSe você continuar, vamos apenas criar o arquivo GestureMode.desktop na sua Área de Trabalho. Nada será instalado agora.\n\nDepois, no Modo Desktop, abra esse arquivo, siga as instruções no terminal e digite sua senha quando for pedida. Ao voltar ao Game Mode, os gestos devem funcionar e este aviso some.\n\nCancelar não altera nada.",
    touchModalOK: "Criar instalador",
    touchModalCancel: "Cancelar",
    notRunning: "Ativado, mas o daemon não está rodando",
    version: "Versão",
    lastError: (e: string) => ` (último erro: ${e})`,
    dashError: (e: string) => ` — ${e}`,
    switcherGesture: "Gesto do switcher",
    switcherGestureDesc:
      "Arraste da borda da tela para abrir o switcher. Precisa da regra udev única do README.",
    optBottom: "Borda inferior",
    optTop: "Borda superior",
    optCornerSwipe: "Canto: arrastar",
    optCornerTap: "Canto: tocar",
    off: "Desligado",
    areaHeight: "Altura da área de acionamento",
    areaHeightDesc: "Altura em pixels da área de borda/canto onde os gestos nascem. Maior = mais fácil de acionar.",
    areaWidth: "Largura da área de ativação",
    areaWidthDesc: "Largura em pixels da faixa central inferior/superior onde o gesto precisa começar. Mais larga é mais fácil de acertar, mas dispara mais em roladas a partir da borda.",
    menuSwipes: "Gestos de borda pros menus Steam",
    menuSwipesDesc:
      "Arraste da esquerda, do topo ou da direita para abrir o menu Steam, o Início ou o Acesso Rápido.",
  },
} as const;

// Menu layout: first section = everything about the switcher itself,
// second section = everything about touch gestures (switcher summon
// gesture, activation-area size, and the Steam/Options edge swipes).
// All switching logic lives in the backend-managed daemon
// (alttab_daemon.py): it listens to the physical keyboard via evdev,
// paints its own window through gamescope's focusable-apps mechanism,
// watches the touchscreen for edge gestures, and opens the Steam
// menus through the SteamUI MenuStore over CDP. This frontend only
// exposes the settings.
function Content() {
  const [langOverride, setLangOverride] = useState<string>(storedOverride);
  const loc: Locale = langOverride === "en" || langOverride === "pt" ? langOverride : clientLocale();
  const t = STR[loc];
  const [status, setStatus] = useState<Status | null>(null);
  const [ttlLocal, setTtlLocal] = useState<number | null>(null);
  const ttlTimer = useRef<number | null>(null);
  const [zoneLocal, setZoneLocal] = useState<number | null>(null);
  const zoneTimer = useRef<number | null>(null);
  const [zoneWLocal, setZoneWLocal] = useState<number | null>(null);
  const zoneWTimer = useRef<number | null>(null);
  const langSynced = useRef(false);

  useEffect(() => {
    let alive = true;
    const poll = async () => {
      try {
        let s = await getStatus();
        // One-time language sync: if the daemon UI language differs
        // from the client language, re-apply settings once (this
        // restarts the daemon with the right ALTTAB_LANG).
        if (!langSynced.current && s.lang !== loc) {
          langSynced.current = true;
          s = await setSettings(s.layout, s.thumb_ttl, s.gesture, s.zone_px, s.menu_gestures, loc, s.footer ?? true, s.theme ?? "steam", s.theme_override ?? true, s.zone_w_px ?? 480);
        }
        if (alive) setStatus(s);
      } catch {}
    };
    void poll();
    const id = window.setInterval(poll, 2000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [loc]);

  const onToggle = async (v: boolean) => {
    try {
      setStatus(await setEnabled(v));
    } catch {}
  };

  const applySettings = async (layout: string, ttl: number, gesture: string, zone: number, menus: boolean, footer: boolean, theme: string, themeOverride: boolean, lang: Locale = loc, zoneW: number = zoneWLocal ?? status?.zone_w_px ?? 480) => {
    try {
      const s = await setSettings(layout, ttl, gesture, zone, menus, lang, footer, theme, themeOverride, zoneW);
      setStatus(s);
      return s;
    } catch {
      return undefined;
    }
  };

  const onLangChange = (v: string) => {
    try { localStorage.setItem(LANG_KEY, v); } catch {}
    langSynced.current = true; // explicit choice wins over the client-locale sync
    setLangOverride(v);
    const newLoc: Locale = v === "en" || v === "pt" ? v : clientLocale();
    void applySettings(
      status?.layout ?? "thumbs",
      status?.thumb_ttl ?? 300,
      status?.gesture ?? "bottom",
      status?.zone_px ?? 50,
      status?.menu_gestures ?? true,
      status?.footer ?? true,
      status?.theme ?? "steam",
      status?.theme_override ?? true,
      newLoc,
    );
  };

  // Keep the local shadow value until the backend responds: clearing
  // it early makes the controlled slider snap back to the old value
  // while the daemon restarts (seconds), which feels like delay.
  const onTtlChange = (v: number) => {
    setTtlLocal(v);
    if (ttlTimer.current) window.clearTimeout(ttlTimer.current);
    ttlTimer.current = window.setTimeout(() => {
      void (async () => {
        await applySettings(
          status?.layout ?? "thumbs",
          v,
          status?.gesture ?? "bottom",
          status?.zone_px ?? 50,
          status?.menu_gestures ?? true,
          status?.footer ?? true,
          status?.theme ?? "steam",
          status?.theme_override ?? true,
        );
        setTtlLocal(null);
      })();
    }, 600);
  };

  const onZoneChange = (v: number) => {
    setZoneLocal(v);
    if (zoneTimer.current) window.clearTimeout(zoneTimer.current);
    zoneTimer.current = window.setTimeout(() => {
      void (async () => {
        await applySettings(
          status?.layout ?? "thumbs",
          status?.thumb_ttl ?? 300,
          status?.gesture ?? "bottom",
          v,
          status?.menu_gestures ?? true,
          status?.footer ?? true,
          status?.theme ?? "steam",
          status?.theme_override ?? true,
        );
        setZoneLocal(null);
      })();
    }, 600);
  };

  const onZoneWChange = (v: number) => {
    setZoneWLocal(v);
    if (zoneWTimer.current) window.clearTimeout(zoneWTimer.current);
    zoneWTimer.current = window.setTimeout(() => {
      void (async () => {
        await applySettings(
          status?.layout ?? "thumbs",
          status?.thumb_ttl ?? 300,
          status?.gesture ?? "bottom",
          status?.zone_px ?? 50,
          status?.menu_gestures ?? true,
          status?.footer ?? true,
          status?.theme ?? "steam",
          status?.theme_override ?? true,
          loc,
          v,
        );
        setZoneWLocal(null);
      })();
    }, 600);
  };

  const layout = status?.layout ?? "thumbs";
  const gesture = status?.gesture ?? "bottom";
  const menuGestures = status?.menu_gestures ?? true;
  const footerOn = status?.footer ?? true;
  const themeValue = status?.theme ?? "steam";
  const overrideOn = status?.theme_override ?? true;
  const ttlValue = ttlLocal ?? status?.thumb_ttl ?? 300;
  const zoneValue = zoneLocal ?? status?.zone_px ?? 50;
  const zoneWValue = zoneWLocal ?? status?.zone_w_px ?? 480;
  const showZoneW = gesture === "bottom" || gesture === "top" || menuGestures;

  return (
    <>
      <PanelSection title="Alt+Tab Switcher">
        <PanelSectionRow>
          <DropdownItem
            layout="below"
            label={t.langLabel}
            rgOptions={[
              { data: "auto", label: t.optAuto },
              { data: "en", label: t.optEn },
              { data: "pt", label: t.optPt },
            ]}
            selectedOption={langOverride}
            onChange={(o) => onLangChange(o.data as string)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField label={t.enableLabel} description={t.enableDesc} checked={!!status?.enabled} onChange={onToggle} />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
            layout="below"
            label={t.layout}
            rgOptions={[
              { data: "thumbs", label: t.thumbs },
              { data: "list", label: t.list },
            ]}
            selectedOption={layout}
            disabled={!status?.enabled}
            onChange={(o) => void applySettings(o.data as string, status?.thumb_ttl ?? 300, gesture, zoneValue, menuGestures, footerOn, themeValue, overrideOn)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <SliderField
            label={t.photoTimer}
            description={t.photoTimerDesc}
            value={ttlValue}
            min={0}
            max={900}
            step={30}
            showValue={true}
            disabled={!status?.enabled || layout !== "thumbs"}
            onChange={onTtlChange}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label={t.footerLabel}
            description={t.footerDesc}
            checked={footerOn}
            disabled={!status?.enabled}
            onChange={(v) => void applySettings(layout, ttlValue, gesture, zoneValue, menuGestures, v, themeValue, overrideOn)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
            layout="below"
            label={t.themeLabel}
            description={t.themeDesc}
            rgOptions={[
              { data: "steam", label: t.optSteam },
              { data: "midnight", label: t.optMidnight },
              { data: "green", label: t.optGreen },
              { data: "purple", label: t.optPurple },
              { data: "amber", label: t.optAmber },
              { data: "contrast", label: t.optContrast },
            ]}
            selectedOption={themeValue}
            disabled={!status?.enabled}
            onChange={(o) => void applySettings(layout, ttlValue, gesture, zoneValue, menuGestures, footerOn, o.data as string, overrideOn)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label={t.themeOverrideLabel}
            description={t.themeOverrideDesc}
            checked={overrideOn}
            disabled={!status?.enabled || themeValue === "steam"}
            onChange={(v) => void applySettings(layout, ttlValue, gesture, zoneValue, menuGestures, footerOn, themeValue, v)}
          />
        </PanelSectionRow>
      </PanelSection>
      {status?.enabled && (status.touch_ok || status.gesture !== "off" || status.menu_gestures) ? (
      <PanelSection title={t.sectionGestures}>
        {!status.touch_ok ? (
          <>
            <PanelSectionRow>
              <div style={{ opacity: 0.85, fontSize: "0.85em", whiteSpace: "pre-wrap", textAlign: "justify" }}>
                {status.touch_installer ? t.touchSetupCreated : t.touchSetupDesc}
              </div>
            </PanelSectionRow>
            <PanelSectionRow>
              <ButtonItem
                layout="below"
                onClick={() => showModal(
                  <ConfirmModal
                    strTitle={t.touchModalTitle}
                    strDescription={t.touchModalBody}
                    strOKButtonText={t.touchModalOK}
                    strCancelButtonText={t.touchModalCancel}
                    onOK={() => { void createTouchInstaller().then(setStatus).catch(() => {}); }}
                  />
                )}
              >
                {status.touch_installer ? t.touchSetupButtonAgain : t.touchSetupButton}
              </ButtonItem>
            </PanelSectionRow>
          </>
        ) : (
        <>
        <PanelSectionRow>
          <DropdownItem
            layout="below"
            label={t.switcherGesture}
            description={t.switcherGestureDesc}
            rgOptions={[
              { data: "bottom", label: t.optBottom },
              { data: "top", label: t.optTop },
              { data: "corners-swipe", label: t.optCornerSwipe },
              { data: "corners-tap", label: t.optCornerTap },
              { data: "off", label: t.off },
            ]}
            selectedOption={gesture}
            disabled={!status?.enabled}
            onChange={(o) => void applySettings(layout, status?.thumb_ttl ?? 300, o.data as string, zoneValue, menuGestures, footerOn, themeValue, overrideOn)}
          />
        </PanelSectionRow>
        {showZoneW ? (
        <PanelSectionRow>
          <SliderField
            label={t.areaWidth}
            description={t.areaWidthDesc}
            value={zoneWValue}
            min={240}
            max={1280}
            step={20}
            showValue={true}
            disabled={!status?.enabled}
            onChange={onZoneWChange}
          />
        </PanelSectionRow>
        ) : null}
        {!(gesture === "off" && !menuGestures) ? (
        <PanelSectionRow>
          <SliderField
            label={t.areaHeight}
            description={t.areaHeightDesc}
            value={zoneValue}
            min={40}
            max={260}
            step={5}
            showValue={true}
            disabled={!status?.enabled}
            onChange={onZoneChange}
          />
        </PanelSectionRow>
        ) : null}
        <PanelSectionRow>
          <ToggleField
            label={t.menuSwipes}
            description={t.menuSwipesDesc}
            checked={menuGestures}
            disabled={!status?.enabled}
            onChange={(v) => void applySettings(layout, ttlValue, gesture, zoneValue, v, footerOn, themeValue, overrideOn)}
          />
        </PanelSectionRow>
        </>
        )}
      </PanelSection>
      ) : null}
      <PanelSectionRow>
        <div style={{ opacity: 0.55, fontSize: "0.8em", textAlign: "center" }}>
          Alt+Tab Switcher {t.version} {status?.version ?? "…"} · {!status ? t.loading : !status.enabled ? t.disabled : status.running ? t.running(status.pid) : t.notRunning}{status?.error ? t.dashError(status.error) : ""}
        </div>
      </PanelSectionRow>
    </>
  );
}

export default definePlugin(() => {
  return {
    // The name shown in various decky menus
    name: "Alt+Tab Switcher",
    // The element displayed at the top of your plugin's menu
    titleView: <>Alt+Tab Switcher</>,
    // The content of your plugin's menu
    content: <Content />,
    // The icon displayed in the plugin list
    icon: <FaExchangeAlt />,
    // The function triggered when your plugin unloads.
    // Backend owns the daemon lifecycle; nothing to clean up here.
    onDismount() {},
  };
});
