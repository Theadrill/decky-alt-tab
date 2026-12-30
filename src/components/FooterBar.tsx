import { useEffect, useState } from "react";
import { STR, type Locale } from "../i18n";
import { withAlpha } from "../themes";
import type { BatteryInfo, Palette, PanelKind } from "../types";
import { BatteryIcon, BluetoothIcon, VolumeIcon, WifiIcon } from "./Icons";

function formatClock(now: Date, loc: Locale): string {
  const t = STR[loc];
  const wd = t.wdShort[now.getDay()];
  const mon = t.monShort[now.getMonth()];
  const day = now.getDate();
  const yr = now.getFullYear();
  const mm = String(now.getMinutes()).padStart(2, "0");
  if (loc === "pt") {
    const hh = String(now.getHours()).padStart(2, "0");
    return `${wd}, ${day} ${mon} ${yr} · ${hh}:${mm}`;
  }
  const rawH = now.getHours();
  const ampm = rawH >= 12 ? "PM" : "AM";
  const hh12 = rawH % 12 || 12;
  return `${wd}, ${mon} ${day}, ${yr} · ${hh12}:${mm} ${ampm}`;
}

export interface FooterBarProps {
  loc: Locale;
  palette: Palette;
  scale: number;
  activePanel: PanelKind;
  focusedIdx: number | null; // 0=calendar, 1=volume, 2=bluetooth, 3=wifi
  volume: number;
  muted: boolean;
  btPowered: boolean;
  btConnectedCount: number;
  wifiEnabled: boolean;
  battery: BatteryInfo;
  onTogglePanel: (panel: Exclude<PanelKind, null>) => void;
}

export function FooterBar({
  loc,
  palette,
  scale,
  activePanel,
  focusedIdx,
  volume,
  muted,
  btPowered,
  btConnectedCount,
  wifiEnabled,
  battery,
  onTogglePanel,
}: FooterBarProps) {
  const s = (n: number) => Math.max(1, Math.round(n * scale));
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 10_000);
    return () => window.clearInterval(id);
  }, []);

  const pillStyle = (
    active: boolean,
    focused: boolean,
    width: number,
    height = s(48),
  ) => ({
    appearance: "none" as const,
    width: width > 0 ? `${width}px` : "auto",
    height: `${height}px`,
    minWidth: 0,
    minHeight: 0,
    padding: width > 0 ? 0 : `0 ${s(14)}px`,
    margin: 0,
    borderRadius: "999px",
    border: active || focused ? `2px solid ${palette.accent}` : "2px solid transparent",
    background: active
      ? withAlpha(palette.accent, 0.22)
      : focused
        ? withAlpha(palette.accent, 0.12)
        : "transparent",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    cursor: "pointer",
    outline: "none",
    boxSizing: "border-box" as const,
    flexShrink: 0,
  });

  return (
    <div
      id="alttab-footer-bar"
      onClick={(ev) => ev.stopPropagation()}
      style={{
        position: "fixed",
        left: 0,
        right: 0,
        bottom: 0,
        height: `${s(64)}px`,
        background: withAlpha(palette.bg, 0.94),
        borderTop: `1px solid ${palette.panelEdge}`,
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        padding: `0 ${s(28)}px 0 ${s(14)}px`,
        boxSizing: "border-box",
        zIndex: 2147483642,
      }}
    >
      <button
        type="button"
        onClick={() => onTogglePanel("calendar")}
        style={pillStyle(activePanel === "calendar", focusedIdx === 0, 0, s(44))}
      >
        <span
          style={{
            color: activePanel === "calendar" ? palette.textSel : palette.textName,
            fontSize: `${s(20)}px`,
            fontWeight: 500,
            whiteSpace: "nowrap",
            fontVariantNumeric: "tabular-nums",
          }}
        >
          {formatClock(now, loc)}
        </span>
      </button>

      <div style={{ display: "flex", alignItems: "center", gap: `${s(10)}px` }}>
        <button
          type="button"
          onClick={() => onTogglePanel("volume")}
          style={pillStyle(activePanel === "volume", focusedIdx === 1, s(56), s(48))}
        >
          <VolumeIcon
            volume={volume}
            muted={muted}
            color={activePanel === "volume" ? palette.textSel : palette.textName}
            size={s(26)}
          />
        </button>

        <button
          type="button"
          onClick={() => onTogglePanel("bluetooth")}
          style={pillStyle(activePanel === "bluetooth", focusedIdx === 2, s(56), s(48))}
        >
          <div style={{ position: "relative", display: "flex", alignItems: "center", justifyContent: "center" }}>
            <BluetoothIcon
              color={
                activePanel === "bluetooth"
                  ? palette.textSel
                  : btPowered
                    ? palette.textName
                    : palette.textMuted
              }
              size={s(24)}
            />
            {btPowered && btConnectedCount > 0 && (
              <span
                style={{
                  position: "absolute",
                  top: `${-s(2)}px`,
                  right: `${-s(4)}px`,
                  width: `${s(8)}px`,
                  height: `${s(8)}px`,
                  borderRadius: "999px",
                  background: palette.accent,
                }}
              />
            )}
          </div>
        </button>

        <button
          type="button"
          onClick={() => onTogglePanel("wifi")}
          style={pillStyle(activePanel === "wifi", focusedIdx === 3, s(56), s(48))}
        >
          <WifiIcon
            enabled={wifiEnabled}
            color={activePanel === "wifi" ? palette.textSel : palette.textName}
            size={s(26)}
          />
        </button>

        {battery.hasBattery && (
          <div style={{ paddingLeft: `${s(10)}px`, display: "flex", alignItems: "center" }}>
            <BatteryIcon
              percent={battery.percent}
              charging={battery.charging}
              plugged={battery.plugged}
              color={palette.textName}
              accent={palette.accent}
              scale={scale}
            />
          </div>
        )}
      </div>
    </div>
  );
}
