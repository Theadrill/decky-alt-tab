import type { PointerEvent, WheelEvent } from "react";
import { useEffect, useRef } from "react";
import { STR, type Locale } from "../i18n";
import { withAlpha } from "../themes";
import type { AudioGroup, Palette } from "../types";
import { ChevronIcon, VolumeIcon } from "./Icons";

function clampPct(v: number): number {
  return Math.max(0, Math.min(100, Math.round(v)));
}

function VolumeTrack({
  value,
  muted,
  palette,
  onChange,
}: {
  value: number;
  muted: boolean;
  palette: Palette;
  onChange: (pct: number) => void;
}) {
  const draggingRef = useRef(false);
  const trackRef = useRef<HTMLDivElement | null>(null);

  const pctFromEvent = (ev: PointerEvent<HTMLDivElement>): number => {
    const rect = (trackRef.current || ev.currentTarget).getBoundingClientRect();
    if (rect.width <= 0) return value;
    return clampPct(((ev.clientX - rect.left) / rect.width) * 100);
  };

  const displayVal = muted ? 0 : clampPct(value);

  return (
    <div
      data-alttab-volume-hit=""
      onPointerDown={(ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        draggingRef.current = true;
        ev.currentTarget.setPointerCapture?.(ev.pointerId);
        onChange(pctFromEvent(ev));
      }}
      onPointerMove={(ev) => {
        if (!draggingRef.current) return;
        ev.stopPropagation();
        onChange(pctFromEvent(ev));
      }}
      onPointerUp={(ev) => {
        if (!draggingRef.current) return;
        ev.stopPropagation();
        draggingRef.current = false;
        ev.currentTarget.releasePointerCapture?.(ev.pointerId);
      }}
      onPointerCancel={() => {
        draggingRef.current = false;
      }}
      style={{
        position: "relative",
        flex: "1 1 auto",
        height: "48px",
        padding: "0 20px",
        margin: 0,
        display: "flex",
        alignItems: "center",
        cursor: "pointer",
        touchAction: "none",
        boxSizing: "border-box",
      }}
    >
      <div
        ref={trackRef}
        style={{
          position: "relative",
          width: "100%",
          height: "14px",
          background: palette.card,
          border: `1px solid ${palette.cardEdge}`,
          boxSizing: "border-box",
        }}
      >
        <div
          style={{
            height: "100%",
            width: `${displayVal}%`,
            background: muted ? palette.textMuted : palette.accent,
          }}
        />
        <div
          style={{
            position: "absolute",
            left: `${displayVal}%`,
            top: "50%",
            transform: "translate(-50%, -50%)",
            width: "28px",
            height: "28px",
            borderRadius: "999px",
            background: "#f2f5fa",
            boxShadow: "0 2px 8px rgba(0, 0, 0, 0.45)",
            pointerEvents: "none",
          }}
        />
      </div>
    </div>
  );
}

function StepButton({
  label,
  palette,
  onStep,
}: {
  label: string;
  palette: Palette;
  onStep: () => void;
}) {
  const holdTimer = useRef<number | null>(null);
  const repeatTimer = useRef<number | null>(null);

  const stop = () => {
    if (holdTimer.current !== null) {
      window.clearTimeout(holdTimer.current);
      holdTimer.current = null;
    }
    if (repeatTimer.current !== null) {
      window.clearInterval(repeatTimer.current);
      repeatTimer.current = null;
    }
  };

  useEffect(() => stop, []);

  return (
    <button
      type="button"
      onPointerDown={(ev) => {
        ev.stopPropagation();
        stop();
        onStep();
        holdTimer.current = window.setTimeout(() => {
          repeatTimer.current = window.setInterval(onStep, 90);
        }, 350);
      }}
      onPointerUp={stop}
      onPointerLeave={stop}
      onPointerCancel={stop}
      style={{
        appearance: "none",
        width: "40px",
        height: "40px",
        minWidth: 0,
        minHeight: 0,
        padding: 0,
        margin: 0,
        borderRadius: "999px",
        border: `1px solid ${palette.cardEdge}`,
        background: palette.card,
        color: palette.textTitle,
        fontSize: "24px",
        fontWeight: 500,
        lineHeight: 1,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        cursor: "pointer",
        outline: "none",
        flexShrink: 0,
        boxSizing: "border-box",
      }}
    >
      {label}
    </button>
  );
}

export interface VolumePanelProps {
  loc: Locale;
  palette: Palette;
  masterVolume: number;
  masterMuted: boolean;
  groups: AudioGroup[];
  popupGroupKey: string | null;
  mutedStreams: Record<number, number>; // streamId -> previous volume before mute
  focusedIdx: number | null; // 0..rowCount-1 = rows, rowCount = master
  onMasterChange: (pct: number) => void;
  onToggleMasterMute: () => void;
  onGroupChange: (group: AudioGroup, pct: number) => void;
  onStreamChange: (streamId: number, pct: number) => void;
  onToggleGroupMute: (group: AudioGroup) => void;
  onToggleStreamMute: (streamId: number, currentVol: number) => void;
  onOpenPopup: (groupKey: string) => void;
  onClosePopup: () => void;
}

export function VolumePanel({
  loc,
  palette,
  masterVolume,
  masterMuted,
  groups,
  popupGroupKey,
  mutedStreams,
  focusedIdx,
  onMasterChange,
  onToggleMasterMute,
  onGroupChange,
  onStreamChange,
  onToggleGroupMute,
  onToggleStreamMute,
  onOpenPopup,
  onClosePopup,
}: VolumePanelProps) {
  const t = STR[loc];
  const popupGroup = popupGroupKey
    ? groups.find((g) => g.key === popupGroupKey) || null
    : null;

  const rowCount = popupGroup ? popupGroup.streams.length : groups.length;
  const masterFocused = focusedIdx === rowCount;

  const onWheelStep = (current: number, setter: (v: number) => void) => (ev: WheelEvent) => {
    ev.stopPropagation();
    const delta = ev.deltaY < 0 ? 1 : -1;
    setter(clampPct(current + delta));
  };

  return (
    <div
      id="alttab-volume-panel"
      onClick={(ev) => ev.stopPropagation()}
      style={{
        position: "fixed",
        left: "50%",
        transform: "translateX(-50%)",
        bottom: "76px",
        width: "800px",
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
      {popupGroup && (
        <div
          style={{
            height: "52px",
            padding: "0 14px",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            borderBottom: `1px solid ${palette.panelEdge}`,
            flexShrink: 0,
          }}
        >
          <button
            type="button"
            onClick={onClosePopup}
            style={{
              appearance: "none",
              border: "none",
              background: "transparent",
              color: palette.textTitle,
              fontSize: "20px",
              fontWeight: 700,
              display: "flex",
              alignItems: "center",
              gap: "8px",
              cursor: "pointer",
              padding: "6px 8px",
              outline: "none",
            }}
          >
            <ChevronIcon dir="left" color={palette.textTitle} size={20} />
            <span>{popupGroup.name}</span>
          </button>
          <button
            type="button"
            onClick={onClosePopup}
            style={{
              appearance: "none",
              width: "36px",
              height: "36px",
              minWidth: 0,
              minHeight: 0,
              border: "none",
              borderRadius: "999px",
              background: "transparent",
              color: palette.textName,
              fontSize: "24px",
              cursor: "pointer",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              outline: "none",
            }}
          >
            ×
          </button>
        </div>
      )}

      <div
        style={{
          overflowY: "auto",
          overflowX: "hidden",
          maxHeight: "min(340px, calc(100vh - 260px))",
          padding: "8px 14px",
          display: "flex",
          flexDirection: "column",
          gap: "4px",
          boxSizing: "border-box",
        }}
      >
        {popupGroup ? (
          popupGroup.streams.map((st, idx) => {
            const isMuted = st.id in mutedStreams || st.volume <= 0;
            const focused = focusedIdx === idx;
            return (
              <div
                key={st.id}
                onWheel={onWheelStep(st.volume, (v) => onStreamChange(st.id, v))}
                style={{
                  height: "58px",
                  flexShrink: 0,
                  padding: "0 8px",
                  display: "flex",
                  alignItems: "center",
                  gap: "12px",
                  borderRadius: "6px",
                  background: focused ? withAlpha(palette.accent, 0.16) : "transparent",
                  border: focused ? `2px solid ${palette.accent}` : "2px solid transparent",
                  boxSizing: "border-box",
                }}
              >
                <button
                  type="button"
                  onClick={() => onToggleStreamMute(st.id, st.volume)}
                  style={{
                    appearance: "none",
                    width: "40px",
                    height: "40px",
                    minWidth: 0,
                    minHeight: 0,
                    padding: 0,
                    border: "none",
                    background: "transparent",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    cursor: "pointer",
                    flexShrink: 0,
                    outline: "none",
                  }}
                >
                  <VolumeIcon
                    volume={st.volume}
                    muted={isMuted}
                    color={isMuted ? palette.textMuted : palette.textTitle}
                    size={26}
                  />
                </button>
                <span
                  style={{
                    width: "196px",
                    flexShrink: 0,
                    color: palette.textTitle,
                    fontSize: "20px",
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  {st.name}
                </span>
                <VolumeTrack
                  value={st.volume}
                  muted={isMuted}
                  palette={palette}
                  onChange={(v) => onStreamChange(st.id, v)}
                />
                <span
                  style={{
                    width: "60px",
                    textAlign: "right",
                    flexShrink: 0,
                    color: isMuted ? palette.textMuted : palette.textTitle,
                    fontSize: "20px",
                    fontWeight: 700,
                    fontVariantNumeric: "tabular-nums",
                  }}
                >
                  {isMuted ? "0%" : `${st.volume}%`}
                </span>
              </div>
            );
          })
        ) : groups.length === 0 ? (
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
            {t.volNoApps}
          </div>
        ) : (
          groups.map((grp, idx) => {
            const allMuted = grp.streams.every((s) => s.id in mutedStreams || s.volume <= 0);
            const focused = focusedIdx === idx;
            const multi = grp.streams.length > 1;
            return (
              <div
                key={grp.key}
                onWheel={onWheelStep(grp.volume, (v) => onGroupChange(grp, v))}
                style={{
                  height: "58px",
                  flexShrink: 0,
                  padding: "0 8px",
                  display: "flex",
                  alignItems: "center",
                  gap: "12px",
                  borderRadius: "6px",
                  background: focused ? withAlpha(palette.accent, 0.16) : "transparent",
                  border: focused ? `2px solid ${palette.accent}` : "2px solid transparent",
                  boxSizing: "border-box",
                }}
              >
                <button
                  type="button"
                  onClick={() => onToggleGroupMute(grp)}
                  style={{
                    appearance: "none",
                    width: "40px",
                    height: "40px",
                    minWidth: 0,
                    minHeight: 0,
                    padding: 0,
                    border: "none",
                    background: "transparent",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    cursor: "pointer",
                    flexShrink: 0,
                    outline: "none",
                  }}
                >
                  <VolumeIcon
                    volume={grp.volume}
                    muted={allMuted}
                    color={allMuted ? palette.textMuted : palette.textTitle}
                    size={26}
                  />
                </button>
                <span
                  style={{
                    width: multi ? "160px" : "196px",
                    flexShrink: 0,
                    color: palette.textTitle,
                    fontSize: "20px",
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  {grp.name}
                </span>
                {multi && (
                  <button
                    type="button"
                    onClick={() => onOpenPopup(grp.key)}
                    style={{
                      appearance: "none",
                      width: "28px",
                      height: "32px",
                      minWidth: 0,
                      minHeight: 0,
                      padding: 0,
                      border: "none",
                      background: "transparent",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      cursor: "pointer",
                      flexShrink: 0,
                      outline: "none",
                    }}
                  >
                    <ChevronIcon dir="right" color={palette.textName} size={18} />
                  </button>
                )}
                <VolumeTrack
                  value={grp.volume}
                  muted={allMuted}
                  palette={palette}
                  onChange={(v) => onGroupChange(grp, v)}
                />
                <span
                  style={{
                    width: "60px",
                    textAlign: "right",
                    flexShrink: 0,
                    color: allMuted ? palette.textMuted : palette.textTitle,
                    fontSize: "20px",
                    fontWeight: 700,
                    fontVariantNumeric: "tabular-nums",
                  }}
                >
                  {allMuted ? "0%" : `${grp.volume}%`}
                </span>
              </div>
            );
          })
        )}
      </div>

      <div
        onWheel={onWheelStep(masterVolume, onMasterChange)}
        style={{
          height: "72px",
          flexShrink: 0,
          borderTop: `1px solid ${palette.panelEdge}`,
          padding: "0 20px",
          display: "flex",
          alignItems: "center",
          gap: "16px",
          background: masterFocused ? withAlpha(palette.accent, 0.16) : "transparent",
          boxShadow: masterFocused ? `inset 0 0 0 2px ${palette.accent}` : "none",
          boxSizing: "border-box",
        }}
      >
        <button
          type="button"
          onClick={onToggleMasterMute}
          style={{
            appearance: "none",
            width: "44px",
            height: "44px",
            minWidth: 0,
            minHeight: 0,
            padding: 0,
            border: "none",
            background: "transparent",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            cursor: "pointer",
            flexShrink: 0,
            outline: "none",
          }}
        >
          <VolumeIcon
            volume={masterVolume}
            muted={masterMuted}
            color={masterMuted ? palette.textMuted : palette.textTitle}
            size={28}
          />
        </button>

        <StepButton
          label="−"
          palette={palette}
          onStep={() => onMasterChange(clampPct(masterVolume - 5))}
        />

        <VolumeTrack
          value={masterVolume}
          muted={masterMuted}
          palette={palette}
          onChange={onMasterChange}
        />

        <StepButton
          label="+"
          palette={palette}
          onStep={() => onMasterChange(clampPct(masterVolume + 5))}
        />

        <span
          style={{
            width: "64px",
            textAlign: "right",
            flexShrink: 0,
            color: masterMuted ? palette.textMuted : palette.textTitle,
            fontSize: "22px",
            fontWeight: 700,
            fontVariantNumeric: "tabular-nums",
          }}
        >
          {masterMuted ? "0%" : `${clampPct(masterVolume)}%`}
        </span>
      </div>
    </div>
  );
}
