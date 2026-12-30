import { STR, type Locale } from "../i18n";
import { withAlpha } from "../themes";
import type { BtDevice, BtState, Palette } from "../types";
import { BluetoothIcon, CheckIcon } from "./Icons";

function PillSwitch({
  checked,
  palette,
  focused,
  onClick,
}: {
  checked: boolean;
  palette: Palette;
  focused: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      style={{
        appearance: "none",
        width: "56px",
        height: "30px",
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
          top: "2px",
          left: checked ? "28px" : "2px",
          width: "22px",
          height: "22px",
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
  state,
  pending,
  powerBusy,
  focusedIdx,
  onTogglePower,
  onToggleDevice,
  onOpenSettings,
}: BluetoothPanelProps) {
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
        bottom: "76px",
        width: "620px",
        maxWidth: "calc(100vw - 32px)",
        maxHeight: "calc(100vh - 110px)",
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
          height: "56px",
          padding: "0 18px",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          borderBottom: `1px solid ${palette.panelEdge}`,
          flexShrink: 0,
          boxSizing: "border-box",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
          <BluetoothIcon color={state.powered ? palette.accent : palette.textMuted} size={24} />
          <span style={{ color: palette.textTitle, fontSize: "22px", fontWeight: 700 }}>
            Bluetooth
          </span>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "12px", opacity: powerBusy ? 0.6 : 1 }}>
          <span style={{ color: palette.textName, fontSize: "20px", fontWeight: 500 }}>
            {state.powered ? t.on : t.off}
          </span>
          <PillSwitch
            checked={state.powered}
            palette={palette}
            focused={focusedIdx === 0}
            onClick={onTogglePower}
          />
        </div>
      </div>

      <div
        style={{
          overflowY: "auto",
          overflowX: "hidden",
          maxHeight: "min(416px, calc(100vh - 250px))",
          display: "flex",
          flexDirection: "column",
          boxSizing: "border-box",
        }}
      >
        {state.devices.length === 0 ? (
          <div
            style={{
              height: "56px",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              color: palette.textMuted,
              fontSize: "19px",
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
                  height: "52px",
                  minWidth: 0,
                  minHeight: 0,
                  padding: "0 18px",
                  margin: 0,
                  border: focused ? `2px solid ${palette.accent}` : "2px solid transparent",
                  background: focused ? withAlpha(palette.accent, 0.16) : "transparent",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: "12px",
                  cursor: "pointer",
                  outline: "none",
                  flexShrink: 0,
                  boxSizing: "border-box",
                  textAlign: "left",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: "12px", minWidth: 0 }}>
                  <BluetoothIcon
                    color={dev.connected ? palette.accent : palette.textMuted}
                    size={22}
                  />
                  <span
                    style={{
                      color: palette.textTitle,
                      fontSize: "20px",
                      fontWeight: 500,
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {dev.name}
                  </span>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: "6px", flexShrink: 0 }}>
                  {!p && dev.connected && <CheckIcon color={palette.accent} size={18} />}
                  <span
                    style={{
                      color: dev.connected && !p ? palette.accent : palette.textMuted,
                      fontSize: "18px",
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

      <div style={{ padding: "12px 14px", flexShrink: 0 }}>
        <button
          type="button"
          onClick={onOpenSettings}
          style={{
            appearance: "none",
            width: "100%",
            height: "48px",
            minWidth: 0,
            minHeight: 0,
            padding: "0 16px",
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
            fontSize: "20px",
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
