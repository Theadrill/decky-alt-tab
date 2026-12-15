import { definePlugin, callable } from "@decky/api";
import { DropdownItem, PanelSection, PanelSectionRow, SliderField, ToggleField } from "@decky/ui";
import { useEffect, useRef, useState } from "react";
import { FaExchangeAlt } from "react-icons/fa";

interface Status {
  enabled: boolean;
  running: boolean;
  pid: number;
  layout: string;
  thumb_ttl: number;
  gesture: string;
  zone_px: number;
  menu_gestures: boolean;
  footer: boolean;
  theme: string;
  theme_override: boolean;
  lang: string;
  touch_ok: boolean;
  error: string;
}

const getStatus = callable<[], Status>("get_status");
const setEnabled = callable<[enabled: boolean], Status>("set_enabled");
const setSettings = callable<[layout: string, thumb_ttl: number, gesture: string, zone_px: number, menu_gestures: boolean, lang: string, footer: boolean, theme: string, theme_override: boolean], Status>("set_settings");

// Locale: en-US (default) or pt-BR, from the Steam client's language
// as seen by the SharedJSContext (navigator.language, e.g. "pt-BR").
type Locale = "en" | "pt";
function detectLocale(): Locale {
  try {
    return (navigator.language || "").toLowerCase().startsWith("pt") ? "pt" : "en";
  } catch {
    return "en";
  }
}

const STR = {
  en: {
    sectionGestures: "Touch gestures",
    enableLabel: "Enable Alt+Tab switcher",
    enableDesc:
      "Windows-style Alt+Tab with live thumbnails in Game Mode: hold Alt, Tab to cycle, release to switch. Super opens the switcher too (Enter confirms, Esc cancels). The touch gestures below can open it as well. Physical keyboard required for Alt+Tab.",
    layout: "Layout",
    thumbs: "Thumbnails",
    list: "List",
    photoTimer: "Photo timer per app",
    photoTimerDesc: "Seconds before re-taking an app's thumbnail (Thumbnails mode only). 0 = retake every time.",
    footerLabel: "Info bar (date, time, battery)",
    footerDesc: "Shows a fixed bar at the bottom of the screen with the current date/time and the battery level.",
    themeLabel: "Color theme",
    themeDesc: "Steam follows the Steam/CSS Loader theme. Built-in themes apply only to this switcher.",
    optSteam: "Steam (follow theme)",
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
    touchWarn: " — touch gestures unavailable (udev rule missing, see README)",
    notRunning: "Enabled but daemon not running",
    lastError: (e: string) => ` (last error: ${e})`,
    dashError: (e: string) => ` — ${e}`,
    switcherGesture: "Switcher gesture",
    switcherGestureDesc:
      "Swipe up from the bottom edge (like Android/iOS home) opens the switcher; tap an app to switch, tap outside to cancel. Needs the one-time udev rule from the README.",
    optBottom: "Swipe up (bottom edge)",
    optTop: "Swipe down (top edge)",
    optCornerSwipe: "Swipe from a corner",
    optCornerTap: "Tap a corner",
    off: "Off",
    areaHeight: "Activation area height",
    areaHeightDesc: "Height in pixels of the edge/corner area where gestures start. Bigger = easier to trigger.",
    menuSwipes: "Steam menu edge swipes",
    menuSwipesDesc:
      "Swipe from the middle of the left edge opens the Steam menu; down from the top-center edge goes to the Steam home screen; from the middle of the right edge opens Quick Access (Options). Uses the activation-area height above.",
  },
  pt: {
    sectionGestures: "Gestos de toque",
    enableLabel: "Ativar o Alt+Tab Switcher",
    enableDesc:
      "Alt+Tab estilo Windows com miniaturas ao vivo no Modo Jogo: segure o Alt, Tab para alternar, solte o Alt para trocar. O Super também abre o switcher (Enter confirma, Esc cancela). Os gestos de toque abaixo também podem abri-lo. Teclado físico necessário para o Alt+Tab.",
    layout: "Layout",
    thumbs: "Miniaturas",
    list: "Lista",
    photoTimer: "Timer da foto por app",
    photoTimerDesc: "Segundos até tirar uma nova foto do app (só no modo Miniaturas). 0 = tirar toda vez.",
    footerLabel: "Barra de informações (data, hora, bateria)",
    footerDesc: "Mostra uma barra fixa na parte inferior da tela com a data/hora atual e o nível de bateria.",
    themeLabel: "Tema de cores",
    themeDesc: "Steam segue o tema da Steam/CSS Loader. Temas próprios valem só pra este switcher.",
    optSteam: "Steam (seguir tema)",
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
    touchWarn: " — gestos de toque indisponíveis (faltando a regra udev, veja o README)",
    notRunning: "Ativado, mas o daemon não está rodando",
    lastError: (e: string) => ` (último erro: ${e})`,
    dashError: (e: string) => ` — ${e}`,
    switcherGesture: "Gesto do switcher",
    switcherGestureDesc:
      "Arrastar da borda inferior pra cima (como o gesto de início do Android/iOS) abre o switcher; toque em um app para trocar, toque fora para cancelar. Precisa da regra udev única do README.",
    optBottom: "Arrastar pra cima (borda inferior)",
    optTop: "Arrastar pra baixo (borda superior)",
    optCornerSwipe: "Arrastar de um canto",
    optCornerTap: "Tocar em um canto",
    off: "Desligado",
    areaHeight: "Altura da área de acionamento",
    areaHeightDesc: "Altura em pixels da área de borda/canto onde os gestos nascem. Maior = mais fácil de acionar.",
    menuSwipes: "Gestos de borda pros menus Steam",
    menuSwipesDesc:
      "Arrastar do meio da borda esquerda abre o menu Steam; de cima do centro pra baixo vai pra tela inicial da Steam; do meio da borda direita abre o Acesso Rápido (Opções). Usa a altura da área acima.",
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
  const t = STR[detectLocale()];
  const loc = detectLocale();
  const [status, setStatus] = useState<Status | null>(null);
  const [ttlLocal, setTtlLocal] = useState<number | null>(null);
  const ttlTimer = useRef<number | null>(null);
  const [zoneLocal, setZoneLocal] = useState<number | null>(null);
  const zoneTimer = useRef<number | null>(null);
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
          s = await setSettings(s.layout, s.thumb_ttl, s.gesture, s.zone_px, s.menu_gestures, loc, s.footer ?? true, s.theme ?? "steam", s.theme_override ?? true);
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

  const applySettings = async (layout: string, ttl: number, gesture: string, zone: number, menus: boolean, footer: boolean, theme: string, themeOverride: boolean) => {
    try {
      const s = await setSettings(layout, ttl, gesture, zone, menus, loc, footer, theme, themeOverride);
      setStatus(s);
      return s;
    } catch {
      return undefined;
    }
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

  const layout = status?.layout ?? "thumbs";
  const gesture = status?.gesture ?? "bottom";
  const menuGestures = status?.menu_gestures ?? true;
  const footerOn = status?.footer ?? true;
  const themeValue = status?.theme ?? "steam";
  const overrideOn = status?.theme_override ?? true;
  const ttlValue = ttlLocal ?? status?.thumb_ttl ?? 300;
  const zoneValue = zoneLocal ?? status?.zone_px ?? 50;

  return (
    <>
      <PanelSection title="Alt+Tab Switcher">
        <PanelSectionRow>
          <ToggleField label={t.enableLabel} description={t.enableDesc} checked={!!status?.enabled} onChange={onToggle} />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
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
        <PanelSectionRow>
          <div style={{ opacity: 0.7, fontSize: "0.85em" }}>
            {!status
              ? t.loading
              : !status.enabled
                ? t.disabled + (status.error ? t.lastError(status.error) : "")
                : status.running
                  ? t.running(status.pid) +
                    ((status.gesture !== "off" || status.menu_gestures) && !status.touch_ok ? t.touchWarn : "")
                  : t.notRunning + (status.error ? t.dashError(status.error) : "")}
          </div>
        </PanelSectionRow>
      </PanelSection>
      <PanelSection title={t.sectionGestures}>
        <PanelSectionRow>
          <DropdownItem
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
        <PanelSectionRow>
          <SliderField
            label={t.areaHeight}
            description={t.areaHeightDesc}
            value={zoneValue}
            min={40}
            max={260}
            step={5}
            showValue={true}
            disabled={!status?.enabled || (gesture === "off" && !menuGestures)}
            onChange={onZoneChange}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label={t.menuSwipes}
            description={t.menuSwipesDesc}
            checked={menuGestures}
            disabled={!status?.enabled}
            onChange={(v) => void applySettings(layout, ttlValue, gesture, zoneValue, v, footerOn, themeValue, overrideOn)}
          />
        </PanelSectionRow>
      </PanelSection>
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
