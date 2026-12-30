import type { CSSProperties, MouseEvent } from "react";
import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { STR, resolveLocale, storedLocaleOverride } from "../i18n";
import { getOverlayMountContainer } from "../steam/overlay";
import type { OverlaySessionState } from "../types";

// v0.2.5 faithful palette (matches docs/screenshots/switcher-thumbs.png & switcher-list.png).
const PALETTE = {
  backdrop: "rgba(10, 14, 22, 0.45)",
  panel: "rgba(35, 38, 47, 0.94)",
  panelEdge: "#4a5064",
  card: "#1d2027",
  cardSel: "#2c3140",
  cardEdge: "#3a3f4d",
  accent: "#6ea8ff",
  textTitle: "#e8eaf0",
  textName: "#c9cedb",
  textSel: "#ffffff",
  textMuted: "#8a90a3",
  selRow: "#3b4a73",
  closeBg: "#b3262e",
  closeArmedBg: "#e5484d",
};

interface SwitcherOverlayProps {
  session: OverlaySessionState | null;
  armedCloseIdx: number | null;
  onCommit: (appid?: string) => void;
  onCancel: () => void;
  onCloseApp: (index: number) => void;
  onDisarmClose: () => void;
}

function CloseButton({
  armed,
  title,
  onClick,
  style,
}: {
  armed: boolean;
  title: string;
  onClick: (ev: MouseEvent<HTMLButtonElement>) => void;
  style?: CSSProperties;
}) {
  return (
    <button
      type="button"
      title={title}
      onClick={onClick}
      style={{
        appearance: "none",
        width: "48px",
        height: "48px",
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
          width: "32px",
          height: "32px",
          borderRadius: "999px",
          background: armed ? PALETTE.closeArmedBg : PALETTE.closeBg,
          border: armed ? "2px solid #ffffff" : "2px solid transparent",
          color: "#ffffff",
          fontSize: "16px",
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

export function SwitcherOverlay({
  session,
  armedCloseIdx,
  onCommit,
  onCancel,
  onCloseApp,
  onDisarmClose,
}: SwitcherOverlayProps) {
  const itemRefs = useRef<Array<HTMLDivElement | null>>([]);

  useEffect(() => {
    if (!session) return;
    const el = itemRefs.current[session.sel];
    el?.scrollIntoView?.({ block: "nearest", behavior: "auto" });
  }, [session?.sessionId, session?.sel]);

  if (!session) return null;

  const container = getOverlayMountContainer();
  if (!container) return null;

  const loc = resolveLocale(storedLocaleOverride());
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
  const thumbsPanelW = Math.max(620, cols * 204 + (cols - 1) * 12 + 48);

  const renderPortal = window.SP_REACTDOM?.createPortal || createPortal;

  const overlayNode = (
    <div
      id="alttab-switcher-overlay-root"
      onClick={(ev) => {
        if (ev.target === ev.currentTarget) onCancel();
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
        padding: "24px 24px 56px 24px",
        zIndex: 2147483640,
        background: PALETTE.backdrop,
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
      {count === 0 ? (
        <div
          onClick={(ev) => ev.stopPropagation()}
          style={{
            background: PALETTE.panel,
            border: `3px solid ${PALETTE.panelEdge}`,
            color: PALETTE.textMuted,
            fontSize: "24px",
            padding: "40px 64px",
            boxShadow: "0 20px 60px rgba(0, 0, 0, 0.55)",
          }}
        >
          {t.empty}
        </div>
      ) : isThumbs ? (
        <div
          onClick={(ev) => {
            ev.stopPropagation();
            if (armedCloseIdx !== null) onDisarmClose();
          }}
          style={{
            background: PALETTE.panel,
            border: `3px solid ${PALETTE.panelEdge}`,
            boxShadow: "0 20px 60px rgba(0, 0, 0, 0.55)",
            width: `${thumbsPanelW}px`,
            maxWidth: "94vw",
            maxHeight: "calc(100vh - 140px)",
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
              lineHeight: "64px",
              height: "64px",
              padding: "0 24px",
              boxSizing: "border-box",
              color: PALETTE.textTitle,
              fontSize: "22px",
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
              padding: "18px 24px 20px 24px",
              display: "grid",
              gridTemplateColumns: `repeat(${cols}, minmax(150px, 204px))`,
              gap: "12px",
              justifyContent: "center",
              boxSizing: "border-box",
            }}
          >
            {session.apps.map((app, idx) => {
              const sel = idx === session.sel;
              const armed = armedCloseIdx === idx;
              return (
                <div
                  key={app.appid}
                  ref={(el) => {
                    itemRefs.current[idx] = el;
                  }}
                  onClick={(ev) => {
                    ev.stopPropagation();
                    onCommit(app.appid);
                  }}
                  style={{
                    position: "relative",
                    height: "172px",
                    background: sel ? PALETTE.cardSel : PALETTE.card,
                    border: sel
                      ? `3px solid ${PALETTE.accent}`
                      : `1px solid ${PALETTE.cardEdge}`,
                    boxSizing: "border-box",
                    padding: "10px 8px 8px 8px",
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
                      height: "116px",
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
                          maxWidth: "184px",
                          maxHeight: "116px",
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
                          width: "44px",
                          height: "44px",
                          objectFit: "contain",
                          display: "block",
                        }}
                      />
                    ) : (
                      <span style={{ color: PALETTE.textMuted, fontSize: "30px" }}>
                        {sel ? "▸" : "▫"}
                      </span>
                    )}
                  </div>

                  <div
                    style={{
                      width: "100%",
                      height: "28px",
                      flexShrink: 0,
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      gap: "8px",
                      overflow: "hidden",
                      padding: "0 4px",
                      boxSizing: "border-box",
                    }}
                  >
                    {app.icon && (
                      <img
                        src={app.icon}
                        alt=""
                        draggable={false}
                        style={{
                          width: "22px",
                          height: "22px",
                          objectFit: "contain",
                          flexShrink: 0,
                        }}
                      />
                    )}
                    <span
                      style={{
                        color: sel ? PALETTE.textSel : PALETTE.textName,
                        fontSize: "16px",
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
                      onClick={(ev) => {
                        ev.stopPropagation();
                        onCloseApp(idx);
                      }}
                      style={{
                        position: "absolute",
                        top: "-16px",
                        right: "-16px",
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
            if (armedCloseIdx !== null) onDisarmClose();
          }}
          style={{
            background: PALETTE.panel,
            border: `3px solid ${PALETTE.panelEdge}`,
            boxShadow: "0 20px 60px rgba(0, 0, 0, 0.55)",
            width: "800px",
            maxWidth: "92vw",
            maxHeight: "calc(100vh - 140px)",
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
              lineHeight: "76px",
              height: "76px",
              padding: "0 20px",
              boxSizing: "border-box",
              color: PALETTE.textTitle,
              fontSize: "22px",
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
              padding: "0 20px 26px 20px",
              display: "flex",
              flexDirection: "column",
              boxSizing: "border-box",
            }}
          >
            {session.apps.map((app, idx) => {
              const sel = idx === session.sel;
              const armed = armedCloseIdx === idx;
              return (
                <div
                  key={app.appid}
                  ref={(el) => {
                    itemRefs.current[idx] = el;
                  }}
                  onClick={(ev) => {
                    ev.stopPropagation();
                    onCommit(app.appid);
                  }}
                  style={{
                    height: "52px",
                    flexShrink: 0,
                    background: sel ? PALETTE.selRow : "transparent",
                    display: "flex",
                    alignItems: "center",
                    padding: "0 8px 0 8px",
                    gap: "12px",
                    cursor: "pointer",
                    boxSizing: "border-box",
                  }}
                >
                  <span
                    style={{
                      width: "20px",
                      color: sel ? PALETTE.textSel : PALETTE.textName,
                      fontSize: "22px",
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
                        width: "40px",
                        height: "40px",
                        objectFit: "contain",
                        flexShrink: 0,
                      }}
                    />
                  ) : (
                    <span style={{ width: "40px", flexShrink: 0 }} />
                  )}
                  <span
                    style={{
                      flex: "1 1 auto",
                      color: sel ? PALETTE.textSel : PALETTE.textName,
                      fontSize: "22px",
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
                      onClick={(ev) => {
                        ev.stopPropagation();
                        onCloseApp(idx);
                      }}
                    />
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );

  return renderPortal(overlayNode, container);
}
