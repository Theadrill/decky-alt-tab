import { callable } from "@decky/api";
import {
  ButtonItem,
  ConfirmModal,
  DropdownItem,
  PanelSection,
  PanelSectionRow,
  SliderField,
  ToggleField,
  showModal,
} from "@decky/ui";
import { useEffect, useRef, useState } from "react";
import {
  STR,
  resolveLocale,
  saveLocaleOverride,
  storedLocaleOverride,
  type Locale,
} from "../i18n";
import { checkOverlaySupport } from "../steam/overlay";
import type { Status } from "../types";

const getStatus = callable<[], Status>("get_status");
const setEnabled = callable<[enabled: boolean], Status>("set_enabled");
const setSettings = callable<
  [
    layout: string,
    thumb_ttl: number,
    gesture: string,
    zone_px: number,
    menu_gestures: boolean,
    lang: string,
    footer: boolean,
    theme: string,
    theme_override: boolean,
    zone_w_px: number,
  ],
  Status
>("set_settings");
const createTouchInstaller = callable<[], Status>("create_touch_installer");

export function SettingsPanel() {
  const [langOverride, setLangOverride] = useState<string>(storedLocaleOverride);
  const loc: Locale = resolveLocale(langOverride);
  const t = STR[loc];
  const [status, setStatus] = useState<Status | null>(null);
  const [ttlLocal, setTtlLocal] = useState<number | null>(null);
  const ttlTimer = useRef<number | null>(null);
  const [zoneLocal, setZoneLocal] = useState<number | null>(null);
  const zoneTimer = useRef<number | null>(null);
  const [zoneWLocal, setZoneWLocal] = useState<number | null>(null);
  const zoneWTimer = useRef<number | null>(null);
  const langSynced = useRef(false);
  const overlayCheck = checkOverlaySupport();

  useEffect(() => {
    let alive = true;
    const poll = async () => {
      try {
        let s = await getStatus();
        if (!langSynced.current && s.lang !== loc) {
          langSynced.current = true;
          s = await setSettings(
            s.layout,
            s.thumb_ttl,
            s.gesture,
            s.zone_px,
            s.menu_gestures,
            loc,
            s.footer ?? true,
            s.theme ?? "steam",
            s.theme_override ?? true,
            s.zone_w_px ?? 480,
          );
        }
        if (alive) setStatus(s);
      } catch {
        // ignore transient errors
      }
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
    } catch {
      // ignore
    }
  };

  const applySettings = async (
    layout: string,
    ttl: number,
    gesture: string,
    zone: number,
    menus: boolean,
    footer: boolean,
    theme: string,
    themeOverride: boolean,
    lang: Locale = loc,
    zoneW: number = zoneWLocal ?? status?.zone_w_px ?? 480,
  ) => {
    try {
      const s = await setSettings(
        layout,
        ttl,
        gesture,
        zone,
        menus,
        lang,
        footer,
        theme,
        themeOverride,
        zoneW,
      );
      setStatus(s);
      return s;
    } catch {
      return undefined;
    }
  };

  const onLangChange = (v: string) => {
    saveLocaleOverride(v);
    langSynced.current = true;
    setLangOverride(v);
    const newLoc = resolveLocale(v);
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
    }, 250);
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
    }, 250);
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
    }, 250);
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
      {!overlayCheck.supported && (
        <PanelSection title="Alt+Tab Switcher">
          <PanelSectionRow>
            <div style={{ color: "#f87171", fontSize: "0.9em", lineHeight: 1.4 }}>
              {t.overlayUnsupported}
              {overlayCheck.reason ? ` (${overlayCheck.reason})` : ""}
            </div>
          </PanelSectionRow>
        </PanelSection>
      )}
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
          <ToggleField
            label={t.enableLabel}
            description={t.enableDesc}
            checked={!!status?.enabled}
            disabled={!overlayCheck.supported}
            onChange={onToggle}
          />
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
            onChange={(o) =>
              void applySettings(
                o.data as string,
                status?.thumb_ttl ?? 300,
                gesture,
                zoneValue,
                menuGestures,
                footerOn,
                themeValue,
                overrideOn,
              )
            }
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
            onChange={(v) =>
              void applySettings(
                layout,
                ttlValue,
                gesture,
                zoneValue,
                menuGestures,
                v,
                themeValue,
                overrideOn,
              )
            }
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
            onChange={(o) =>
              void applySettings(
                layout,
                ttlValue,
                gesture,
                zoneValue,
                menuGestures,
                footerOn,
                o.data as string,
                overrideOn,
              )
            }
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label={t.themeOverrideLabel}
            description={t.themeOverrideDesc}
            checked={overrideOn}
            disabled={!status?.enabled || themeValue === "steam"}
            onChange={(v) =>
              void applySettings(
                layout,
                ttlValue,
                gesture,
                zoneValue,
                menuGestures,
                footerOn,
                themeValue,
                v,
              )
            }
          />
        </PanelSectionRow>
      </PanelSection>
      {status?.enabled &&
      (status.touch_ok || status.gesture !== "off" || status.menu_gestures) ? (
        <PanelSection title={t.sectionGestures}>
          {!status.touch_ok ? (
            <>
              <PanelSectionRow>
                <div
                  style={{
                    opacity: 0.85,
                    fontSize: "0.85em",
                    whiteSpace: "pre-wrap",
                    textAlign: "justify",
                  }}
                >
                  {status.touch_installer ? t.touchSetupCreated : t.touchSetupDesc}
                </div>
              </PanelSectionRow>
              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  onClick={() =>
                    showModal(
                      <ConfirmModal
                        strTitle={t.touchModalTitle}
                        strDescription={t.touchModalBody}
                        strOKButtonText={t.touchModalOK}
                        strCancelButtonText={t.touchModalCancel}
                        onOK={() => {
                          void createTouchInstaller().then(setStatus).catch(() => {});
                        }}
                      />,
                    )
                  }
                >
                  {status.touch_installer
                    ? t.touchSetupButtonAgain
                    : t.touchSetupButton}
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
                  onChange={(o) =>
                    void applySettings(
                      layout,
                      status?.thumb_ttl ?? 300,
                      o.data as string,
                      zoneValue,
                      menuGestures,
                      footerOn,
                      themeValue,
                      overrideOn,
                    )
                  }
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
                  onChange={(v) =>
                    void applySettings(
                      layout,
                      ttlValue,
                      gesture,
                      zoneValue,
                      v,
                      footerOn,
                      themeValue,
                      overrideOn,
                    )
                  }
                />
              </PanelSectionRow>
            </>
          )}
        </PanelSection>
      ) : null}
      <PanelSectionRow>
        <div style={{ opacity: 0.55, fontSize: "0.8em", textAlign: "center" }}>
          Alt+Tab Switcher {t.version} {status?.version ?? "…"} ·{" "}
          {!status
            ? t.loading
            : !status.enabled
              ? t.disabled
              : status.running
                ? t.running(status.pid)
                : t.notRunning}
          {status?.error ? t.dashError(status.error) : ""}
        </div>
      </PanelSectionRow>
    </>
  );
}
