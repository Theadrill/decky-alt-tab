import { STR, type Locale } from "../i18n";
import { withAlpha } from "../themes";
import type { BtDevice, BtState, Palette } from "../types";
import { BluetoothIcon, CheckIcon } from "./Icons";

function PillSwitch({
  checked,
  palette,
  focused,
  scale,
  onClick,
}: {
  checked: boolean;
  palette: Palette;
  focused: boolean;
  scale: number;
  onClick: () => void;
}) {
  const s = (n: number) => Math.max(1, Math.round(n * scale));
  return (
    <button
      type="button"
      onClick={onClick}
      style={{
        appearance: "none",
        width: `${s(54)}px`,
        height: `${s(28)}px`,
        minWidth: 0,
        minHeight: 0,
        padding: 0,
        margin: 0,
        borderRadius: "999px",
        border: focused ? `2px solid #ffffff` : `2px solid ${checked ? palette.accent : palette.cardEdge}`,
        background: checked ? palette.accent : palette.card,
        position: "relative",
        cursor: "pointer",
        outline: "none",
        flexShrink: 0,
        boxSizing: "border-box",
      }}
    >
      <span
        style={{
          position: "absolute",
          top: `${s(2)}px`,
          left: checked ? `${s(28)}px` : `${s(2)}px`,
          width: `${s(20)}px`,
          height: `${s(20)}px`,
          borderRadius: "999px",
          background: "#f2f5fa",
          boxShadow: "0 1px 4px rgba(0, 0, 0, 0.45)",
        }}
      />
    </button>
  );
}

export interface BluetoothPanelProps {
  loc: Locale;
  palette: Palette;
  scale: number;
  state: BtState;
  pending: Record<string, "connect" | "disconnect">;
  powerBusy: boolean;
  focusedIdx: number | null; // 0=power, 1..N=devices, N+1=new device
  onTogglePower: () => void;
  onToggleDevice: (dev: BtDevice) => void;
  onOpenSettings: () => void;
}

export function BluetoothPanel({
  loc,
  palette,
  scale,
  state,
  pending,
  powerBusy,
  focusedIdx,
  onTogglePower,
  onToggleDevice,
  onOpenSettings,
}: BluetoothPanelProps) {
  const s = (n: number) => Math.max(1, Math.round(n * scale));
  const t = STR[loc];
  const newBtnIdx = state.devices.length + 1;

  return (
    <div
      id="alttab-bluetooth-panel"
      onClick={(ev) => ev.stopPropagation()}
      style={{
        position: "fixed",
        left: "50%",
        transform: "translateX(-50%)",
        bottom: `${s(74)}px`,
        width: `${s(620)}px`,
        maxWidth: `calc(100vw - ${s(32)}px)`,
        maxHeight: `calc(100vh - ${s(96)}px)`,
        background: palette.panel,
        backdropFilter: "blur(14px)",
        border: `2px solid ${palette.panelEdge}`,
        boxShadow: "0 18px 48px rgba(0, 0, 0, 0.58)",
        zIndex: 2147483643,
        display: "flex",
        flexDirection: "column",
        overflow: "hidden",
        boxSizing: "border-box",
      }}
    >
      <div
        style={{
          height: `${s(54)}px`,
          padding: `0 ${s(18)}px`,
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          borderBottom: `1px solid ${palette.panelEdge}`,
          flexShrink: 0,
          boxSizing: "border-box",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: `${s(12)}px` }}>
          <BluetoothIcon color={state.powered ? palette.accent : palette.textMuted} size={s(24)} />
          <span style={{ color: palette.textTitle, fontSize: `${s(22)}px`, fontWeight: 700 }}>
            Bluetooth
          </span>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: `${s(12)}px`, opacity: powerBusy ? 0.6 : 1 }}>
          <span style={{ color: palette.textName, fontSize: `${s(20)}px`, fontWeight: 500 }}>
            {state.powered ? t.on : t.off}
          </span>
          <PillSwitch
            checked={state.powered}
            palette={palette}
            focused={focusedIdx === 0}
            scale={scale}
            onClick={onTogglePower}
          />
        </div>
      </div>

      <div
        style={{
          overflowY: "auto",
          overflowX: "hidden",
          maxHeight: `min(${s(400)}px, calc(100vh - ${s(230)}px))`,
          display: "flex",
          flexDirection: "column",
          boxSizing: "border-box",
        }}
      >
        {state.devices.length === 0 ? (
          <div
            style={{
              height: `${s(52)}px`,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              color: palette.textMuted,
              fontSize: `${s(19)}px`,
            }}
          >
            {t.btNone}
          </div>
        ) : (
          state.devices.map((dev, idx) => {
            const p = pending[dev.addr];
            const focused = focusedIdx === idx + 1;
            const statusText =
              p === "connect"
                ? t.btConnecting
                : p === "disconnect"
                  ? t.btDisconnecting
                  : dev.connected
                    ? t.btConnected
                    : t.btPaired;
            return (
              <button
                key={dev.addr}
                type="button"
                onClick={() => onToggleDevice(dev)}
                style={{
                  appearance: "none",
                  width: "100%",
                  height: `${s(50)}px`,
                  minWidth: 0,
                  minHeight: 0,
                  padding: `0 ${s(18)}px`,
                  margin: 0,
                  border: focused ? `2px solid ${palette.accent}` : "2px solid transparent",
                  background: focused ? withAlpha(palette.accent, 0.16) : "transparent",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: `${s(12)}px`,
                  cursor: "pointer",
                  outline: "none",
                  flexShrink: 0,
                  boxSizing: "border-box",
                  textAlign: "left",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: `${s(12)}px`, minWidth: 0 }}>
                  <BluetoothIcon
                    color={dev.connected ? palette.accent : palette.textMuted}
                    size={s(22)}
                  />
                  <span
                    style={{
                      color: palette.textTitle,
                      fontSize: `${s(20)}px`,
                      fontWeight: 500,
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {dev.name}
                  </span>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: `${s(6)}px`, flexShrink: 0 }}>
                  {!p && dev.connected && <CheckIcon color={palette.accent} size={s(18)} />}
                  <span
                    style={{
                      color: dev.connected && !p ? palette.accent : palette.textMuted,
                      fontSize: `${s(18)}px`,
                      fontWeight: dev.connected && !p ? 700 : 500,
                    }}
                  >
                    {statusText}
                  </span>
                </div>
              </button>
            );
          })
        )}
      </div>

      <div style={{ padding: `${s(12)}px ${s(14)}px`, flexShrink: 0 }}>
        <button
          type="button"
          onClick={onOpenSettings}
          style={{
            appearance: "none",
            width: "100%",
            height: `${s(46)}px`,
            minWidth: 0,
            minHeight: 0,
            padding: `0 ${s(16)}px`,
            margin: 0,
            border:
              focusedIdx === newBtnIdx
                ? `2px solid #ffffff`
                : `2px solid ${palette.accent}`,
            background:
              focusedIdx === newBtnIdx
                ? withAlpha(palette.accent, 0.34)
                : withAlpha(palette.accent, 0.16),
            color: palette.textTitle,
            fontSize: `${s(20)}px`,
            fontWeight: 700,
            cursor: "pointer",
            outline: "none",
            boxSizing: "border-box",
          }}
        >
          {t.btNewDevice}
        </button>
      </div>
    </div>
  );
}
