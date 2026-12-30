import type { CSSProperties, MouseEvent } from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { STR, resolveLocale, storedLocaleOverride } from "../i18n";
import { getOverlayMountContainer, getOverlayWindow } from "../steam/overlay";
import { computeUiScale, resolvePalette, withAlpha } from "../themes";
import type { OverlaySessionControls } from "../hooks/useOverlaySession";
import { BluetoothPanel } from "./BluetoothPanel";
import { CalendarPanel } from "./CalendarPanel";
import { FooterBar } from "./FooterBar";
import { VolumePanel } from "./VolumePanel";
import { WifiPanel } from "./WifiPanel";

function CloseButton({
  armed,
  title,
  closeBg,
  closeArmedBg,
  scale,
  onClick,
  style,
}: {
  armed: boolean;
  title: string;
  closeBg: string;
  closeArmedBg: string;
  scale: number;
  onClick: (ev: MouseEvent<HTMLButtonElement>) => void;
  style?: CSSProperties;
}) {
  const s = (n: number) => Math.max(1, Math.round(n * scale));
  return (
    <button
      type="button"
      title={title}
      onClick={onClick}
      style={{
        appearance: "none",
        width: `${s(44)}px`,
        height: `${s(44)}px`,
        minWidth: 0,
        minHeight: 0,
        padding: 0,
        margin: 0,
        border: "none",
        background: "transparent",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        cursor: "pointer",
        flexShrink: 0,
        outline: "none",
        ...style,
      }}
    >
      <span
        style={{
          width: `${s(30)}px`,
          height: `${s(30)}px`,
          borderRadius: "999px",
          background: armed ? closeArmedBg : closeBg,
          border: armed ? "2px solid #ffffff" : "2px solid transparent",
          color: "#ffffff",
          fontSize: `${s(15)}px`,
          fontWeight: 700,
          lineHeight: "1",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          boxSizing: "border-box",
          boxShadow: "0 2px 6px rgba(0, 0, 0, 0.45)",
        }}
      >
        {armed ? "✓" : "×"}
      </span>
    </button>
  );
}

function SideMenuButton({
  label,
  side,
  focused,
  accent,
  panelBg,
  textColor,
  scale,
  onClick,
}: {
  label: string;
  side: "left" | "right";
  focused: boolean;
  accent: string;
  panelBg: string;
  textColor: string;
  scale: number;
  onClick: () => void;
}) {
  const s = (n: number) => Math.max(1, Math.round(n * scale));
  return (
    <button
      type="button"
      onClick={(ev) => {
        ev.stopPropagation();
        onClick();
      }}
      style={{
        appearance: "none",
        position: "fixed",
        top: "50%",
        [side]: `${s(12)}px`,
        transform: "translateY(-50%)",
        width: `${s(104)}px`,
        height: `${s(56)}px`,
        minWidth: 0,
        minHeight: 0,
        padding: 0,
        margin: 0,
        borderRadius: `${s(6)}px`,
        border: focused ? "2px solid #ffffff" : `2px solid ${accent}`,
        background: focused ? withAlpha(accent, 0.35) : panelBg,
        color: textColor,
        fontSize: `${s(15)}px`,
        fontWeight: 700,
        letterSpacing: "0.06em",
        boxShadow: focused
          ? `0 0 0 2px ${accent}, 0 10px 28px rgba(0,0,0,0.55)`
          : "0 8px 24px rgba(0, 0, 0, 0.48)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        cursor: "pointer",
        outline: "none",
        zIndex: 2147483641,
        boxSizing: "border-box",
      }}
    >
      {label}
    </button>
  );
}

export function SwitcherOverlay({ ctrl }: { ctrl: OverlaySessionControls }) {
  const { session, settings, armedCloseIdx, activePanel, focusZone, footerIdx, panelIdx } =
    ctrl;
  const itemRefs = useRef<Array<HTMLDivElement | null>>([]);

  useEffect(() => {
    if (!session) return;
    const el = itemRefs.current[session.sel];
    el?.scrollIntoView?.({ block: "nearest", behavior: "auto" });
  }, [session?.sessionId, session?.sel]);

  const bw = getOverlayWindow();
  const [uiScale, setUiScale] = useState(() => computeUiScale(bw));

  useEffect(() => {
    const update = () => setUiScale(computeUiScale(bw));
    update();
    bw?.addEventListener("resize", update);
    return () => bw?.removeEventListener("resize", update);
  }, [bw, session?.sessionId]);

  const palette = useMemo(
    () => resolvePalette(settings.theme, settings.theme_override, bw),
    [settings.theme, settings.theme_override, session?.sessionId, bw],
  );

  if (!session) return null;

  const container = getOverlayMountContainer();
  if (!container) return null;

  const s = (n: number) => Math.max(1, Math.round(n * uiScale));

  const override = storedLocaleOverride();
  const loc =
    override === "en" || override === "pt"
      ? override
      : settings.lang === "pt" || settings.lang === "en"
        ? settings.lang
        : resolveLocale("auto");
  const t = STR[loc];
  const hint =
    session.mode === "touch"
      ? t.hintTouch
      : session.sticky
        ? t.hintSticky
        : t.hintAlt;

  const isThumbs = session.layout === "thumbs";
  const count = session.apps.length;
  const cols = Math.max(1, Math.min(count || 1, 5));
  const thumbsPanelW = Math.max(s(620), cols * s(204) + (cols - 1) * s(12) + s(48));
  const bottomPad = settings.footer ? 88 : 36;
  const panelMaxH = `calc(100vh - ${s(settings.footer ? 144 : 84)}px)`;
  const appsFocused = focusZone === "apps";
  const btConnectedCount = ctrl.btState.devices.filter((d) => d.connected).length;

  const renderPortal = window.SP_REACTDOM?.createPortal || createPortal;

  const overlayNode = (
    <div
      id="alttab-switcher-overlay-root"
      onClick={(ev) => {
        if (ev.target !== ev.currentTarget) return;
        if (activePanel !== null) ctrl.closePanel();
        else ctrl.cancel();
      }}
      style={{
        position: "fixed",
        top: 0,
        left: 0,
        right: 0,
        bottom: 0,
        width: "100vw",
        height: "100vh",
        margin: 0,
        padding: `${s(24)}px ${s(132)}px ${s(bottomPad)}px ${s(132)}px`,
        zIndex: 2147483640,
        background: palette.backdrop,
        backdropFilter: "blur(12px)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        fontFamily: "sans-serif",
        userSelect: "none",
        pointerEvents: "auto",
        boxSizing: "border-box",
      }}
    >
      <SideMenuButton
        label={t.btnSteam}
        side="left"
        focused={focusZone === "side-left"}
        accent={palette.accent}
        panelBg={palette.panel}
        textColor={palette.textTitle}
        scale={uiScale}
        onClick={() => ctrl.openMenuAndClose("MAIN")}
      />

      <SideMenuButton
        label={t.btnOptions}
        side="right"
        focused={focusZone === "side-right"}
        accent={palette.accent}
        panelBg={palette.panel}
        textColor={palette.textTitle}
        scale={uiScale}
        onClick={() => ctrl.openMenuAndClose("QA")}
      />

      {count === 0 ? (
        <div
          onClick={(ev) => ev.stopPropagation()}
          style={{
            background: palette.panel,
            border: `3px solid ${palette.panelEdge}`,
            color: palette.textMuted,
            fontSize: `${s(24)}px`,
            padding: `${s(40)}px ${s(64)}px`,
            boxShadow: "0 20px 60px rgba(0, 0, 0, 0.55)",
          }}
        >
          {t.empty}
        </div>
      ) : isThumbs ? (
        <div
          onClick={(ev) => {
            ev.stopPropagation();
            if (activePanel !== null) ctrl.closePanel();
            else if (armedCloseIdx !== null) ctrl.disarmClose();
          }}
          style={{
            background: palette.panel,
            border: `3px solid ${palette.panelEdge}`,
            boxShadow: "0 20px 60px rgba(0, 0, 0, 0.55)",
            width: `${thumbsPanelW}px`,
            maxWidth: `calc(100vw - ${s(256)}px)`,
            maxHeight: panelMaxH,
            display: "flex",
            flexDirection: "column",
            boxSizing: "border-box",
            overflow: "hidden",
          }}
        >
          <div
            style={{
              display: "block",
              width: "100%",
              flexShrink: 0,
              textAlign: "center",
              lineHeight: `${s(60)}px`,
              height: `${s(60)}px`,
              padding: `0 ${s(24)}px`,
              boxSizing: "border-box",
              color: palette.textTitle,
              fontSize: `${s(22)}px`,
              fontWeight: 700,
              whiteSpace: "nowrap",
              overflow: "hidden",
              textOverflow: "ellipsis",
            }}
          >
            {`${t.title}  ${hint.trim()}`}
          </div>

          <div
            style={{
              overflowY: "auto",
              overflowX: "hidden",
              touchAction: "pan-y",
              padding: `${s(18)}px ${s(20)}px ${s(18)}px ${s(20)}px`,
              display: "grid",
              gridTemplateColumns: `repeat(${cols}, minmax(0, ${s(204)}px))`,
              gap: `${s(12)}px`,
              justifyContent: "center",
              boxSizing: "border-box",
            }}
          >
            {session.apps.map((app, idx) => {
              const sel = appsFocused && idx === session.sel;
              const armed = armedCloseIdx === idx;
              return (
                <div
                  key={app.id}
                  ref={(el) => {
                    itemRefs.current[idx] = el;
                  }}
                  onClick={(ev) => {
                    ev.stopPropagation();
                    ctrl.commit(app.appid, app.win);
                  }}
                  style={{
                    position: "relative",
                    height: `${s(172)}px`,
                    background: sel ? palette.cardSel : palette.card,
                    border: sel
                      ? `3px solid ${palette.accent}`
                      : `1px solid ${palette.cardEdge}`,
                    boxSizing: "border-box",
                    padding: `${s(10)}px ${s(8)}px ${s(8)}px ${s(8)}px`,
                    display: "flex",
                    flexDirection: "column",
                    alignItems: "center",
                    justifyContent: "space-between",
                    cursor: "pointer",
                  }}
                >
                  <div
                    style={{
                      width: "100%",
                      height: `${s(116)}px`,
                      flexShrink: 0,
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      overflow: "hidden",
                    }}
                  >
                    {app.thumb ? (
                      <img
                        src={app.thumb}
                        alt={app.name}
                        draggable={false}
                        style={{
                          maxWidth: `${s(184)}px`,
                          maxHeight: `${s(116)}px`,
                          width: "100%",
                          height: "100%",
                          objectFit: "contain",
                          display: "block",
                        }}
                      />
                    ) : app.icon ? (
                      <img
                        src={app.icon}
                        alt={app.name}
                        draggable={false}
                        style={{
                          width: `${s(44)}px`,
                          height: `${s(44)}px`,
                          objectFit: "contain",
                          display: "block",
                        }}
                      />
                    ) : (
                      <span style={{ color: palette.textMuted, fontSize: `${s(30)}px` }}>
                        {sel ? "▸" : "▫"}
                      </span>
                    )}
                  </div>

                  <div
                    style={{
                      width: "100%",
                      height: `${s(28)}px`,
                      flexShrink: 0,
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      gap: `${s(8)}px`,
                      overflow: "hidden",
                      padding: `0 ${s(4)}px`,
                      boxSizing: "border-box",
                    }}
                  >
                    {app.icon && (
                      <img
                        src={app.icon}
                        alt=""
                        draggable={false}
                        style={{
                          width: `${s(22)}px`,
                          height: `${s(22)}px`,
                          objectFit: "contain",
                          flexShrink: 0,
                        }}
                      />
                    )}
                    <span
                      style={{
                        color: sel ? palette.textSel : palette.textName,
                        fontSize: `${s(16)}px`,
                        whiteSpace: "nowrap",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                      }}
                    >
                      {app.name}
                    </span>
                  </div>

                  {app.closable && (
                    <CloseButton
                      armed={armed}
                      title={armed ? t.closeConfirm : t.closeApp}
                      closeBg={palette.closeBg}
                      closeArmedBg={palette.closeArmedBg}
                      scale={uiScale}
                      onClick={(ev) => {
                        ev.stopPropagation();
                        ctrl.closeApp(idx);
                      }}
                      style={{
                        position: "absolute",
                        top: `${-s(14)}px`,
                        right: `${-s(14)}px`,
                        zIndex: 2,
                      }}
                    />
                  )}
                </div>
              );
            })}
          </div>
        </div>
      ) : (
        <div
          onClick={(ev) => {
            ev.stopPropagation();
            if (activePanel !== null) ctrl.closePanel();
            else if (armedCloseIdx !== null) ctrl.disarmClose();
          }}
          style={{
            background: palette.panel,
            border: `3px solid ${palette.panelEdge}`,
            boxShadow: "0 20px 60px rgba(0, 0, 0, 0.55)",
            width: `${s(800)}px`,
            maxWidth: `calc(100vw - ${s(256)}px)`,
            maxHeight: panelMaxH,
            display: "flex",
            flexDirection: "column",
            boxSizing: "border-box",
            overflow: "hidden",
          }}
        >
          <div
            style={{
              display: "block",
              width: "100%",
              flexShrink: 0,
              textAlign: "center",
              lineHeight: `${s(68)}px`,
              height: `${s(68)}px`,
              padding: `0 ${s(20)}px`,
              boxSizing: "border-box",
              color: palette.textTitle,
              fontSize: `${s(22)}px`,
              fontWeight: 700,
              whiteSpace: "nowrap",
              overflow: "hidden",
              textOverflow: "ellipsis",
            }}
          >
            {`${t.title}  ${hint.trim()}`}
          </div>

          <div
            style={{
              overflowY: "auto",
              overflowX: "hidden",
              touchAction: "pan-y",
              padding: `0 ${s(20)}px ${s(24)}px ${s(20)}px`,
              display: "flex",
              flexDirection: "column",
              boxSizing: "border-box",
            }}
          >
            {session.apps.map((app, idx) => {
              const sel = appsFocused && idx === session.sel;
              const armed = armedCloseIdx === idx;
              return (
                <div
                  key={app.id}
                  ref={(el) => {
                    itemRefs.current[idx] = el;
                  }}
                  onClick={(ev) => {
                    ev.stopPropagation();
                    ctrl.commit(app.appid, app.win);
                  }}
                  style={{
                    height: `${s(52)}px`,
                    flexShrink: 0,
                    background: sel ? palette.selRow : "transparent",
                    display: "flex",
                    alignItems: "center",
                    padding: `0 ${s(8)}px`,
                    gap: `${s(12)}px`,
                    cursor: "pointer",
                    boxSizing: "border-box",
                  }}
                >
                  <span
                    style={{
                      width: `${s(20)}px`,
                      color: sel ? palette.textSel : palette.textName,
                      fontSize: `${s(22)}px`,
                      textAlign: "center",
                      flexShrink: 0,
                    }}
                  >
                    {sel ? "▸" : ""}
                  </span>
                  {app.icon ? (
                    <img
                      src={app.icon}
                      alt=""
                      draggable={false}
                      style={{
                        width: `${s(38)}px`,
                        height: `${s(38)}px`,
                        objectFit: "contain",
                        flexShrink: 0,
                      }}
                    />
                  ) : (
                    <span style={{ width: `${s(38)}px`, flexShrink: 0 }} />
                  )}
                  <span
                    style={{
                      flex: "1 1 auto",
                      color: sel ? palette.textSel : palette.textName,
                      fontSize: `${s(22)}px`,
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {app.name}
                  </span>
                  {app.closable && (
                    <CloseButton
                      armed={armed}
                      title={armed ? t.closeConfirm : t.closeApp}
                      closeBg={palette.closeBg}
                      closeArmedBg={palette.closeArmedBg}
                      scale={uiScale}
                      onClick={(ev) => {
                        ev.stopPropagation();
                        ctrl.closeApp(idx);
                      }}
                    />
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {settings.footer && activePanel === "calendar" && (
        <CalendarPanel
          loc={loc}
          palette={palette}
          scale={uiScale}
          focusedIdx={focusZone === "panel" ? panelIdx : null}
          viewYear={ctrl.calYear}
          viewMonth={ctrl.calMonth}
          collapsed={ctrl.calCollapsed}
          onToggleCollapse={ctrl.toggleCalCollapse}
          onShiftMonth={ctrl.shiftCalMonth}
        />
      )}

      {settings.footer && activePanel === "volume" && (
        <VolumePanel
          loc={loc}
          palette={palette}
          scale={uiScale}
          masterVolume={ctrl.masterVolume}
          masterMuted={ctrl.masterMuted}
          groups={ctrl.audioGroups}
          popupGroupKey={ctrl.volPopupGroupKey}
          mutedStreams={ctrl.mutedStreams}
          focusedIdx={focusZone === "panel" ? panelIdx : null}
          onMasterChange={ctrl.setMasterVol}
          onToggleMasterMute={ctrl.toggleMasterMute}
          onGroupChange={ctrl.setGroupVol}
          onStreamChange={ctrl.setStreamVol}
          onToggleGroupMute={ctrl.toggleGroupMute}
          onToggleStreamMute={ctrl.toggleStreamMute}
          onOpenPopup={ctrl.openVolPopup}
          onClosePopup={ctrl.closeVolPopup}
        />
      )}

      {settings.footer && activePanel === "bluetooth" && (
        <BluetoothPanel
          loc={loc}
          palette={palette}
          scale={uiScale}
          state={ctrl.btState}
          pending={ctrl.btPending}
          powerBusy={ctrl.btPowerBusy}
          focusedIdx={focusZone === "panel" ? panelIdx : null}
          onTogglePower={ctrl.toggleBtPower}
          onToggleDevice={ctrl.toggleBtDevice}
          onOpenSettings={() => ctrl.openSettingsAndClose("Bluetooth")}
        />
      )}

      {settings.footer && activePanel === "wifi" && (
        <WifiPanel
          loc={loc}
          palette={palette}
          scale={uiScale}
          state={ctrl.wifiState}
          pending={ctrl.wifiPending}
          powerBusy={ctrl.wifiPowerBusy}
          focusedIdx={focusZone === "panel" ? panelIdx : null}
          onTogglePower={ctrl.toggleWifiPower}
          onToggleNetwork={ctrl.toggleWifiNetwork}
          onOpenSettings={() => ctrl.openSettingsAndClose("Internet")}
        />
      )}

      {settings.footer && (
        <FooterBar
          loc={loc}
          palette={palette}
          scale={uiScale}
          activePanel={activePanel}
          focusedIdx={focusZone === "footer" ? footerIdx : null}
          volume={ctrl.masterVolume}
          muted={ctrl.masterMuted}
          btPowered={ctrl.btState.powered}
          btConnectedCount={btConnectedCount}
          wifiEnabled={ctrl.wifiState.enabled}
          battery={ctrl.battery}
          onTogglePanel={ctrl.togglePanel}
        />
      )}
    </div>
  );

  return renderPortal(overlayNode, container);
}
