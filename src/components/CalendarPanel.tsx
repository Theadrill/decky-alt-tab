import { useMemo, useState } from "react";
import { STR, type Locale } from "../i18n";
import { withAlpha } from "../themes";
import type { Palette } from "../types";
import { ChevronIcon } from "./Icons";

interface CalCell {
  year: number;
  month: number;
  day: number;
  inMonth: boolean;
}

function buildGrid(year: number, month: number): CalCell[] {
  const firstDow = new Date(year, month, 1).getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const daysInPrev = new Date(year, month, 0).getDate();

  const cells: CalCell[] = [];
  for (let i = firstDow - 1; i >= 0; i--) {
    const d = daysInPrev - i;
    const pm = month === 0 ? 11 : month - 1;
    const py = month === 0 ? year - 1 : year;
    cells.push({ year: py, month: pm, day: d, inMonth: false });
  }
  for (let d = 1; d <= daysInMonth; d++) {
    cells.push({ year, month, day: d, inMonth: true });
  }
  let nextDay = 1;
  while (cells.length < 42) {
    const nm = month === 11 ? 0 : month + 1;
    const ny = month === 11 ? year + 1 : year;
    cells.push({ year: ny, month: nm, day: nextDay++, inMonth: false });
  }
  return cells;
}

function formatHeaderToday(now: Date, loc: Locale): string {
  const t = STR[loc];
  const wd = t.calWdFull[now.getDay()];
  const mon = t.calMonths[now.getMonth()];
  if (loc === "pt") {
    return `${wd}, ${now.getDate()} de ${mon.toLowerCase()}`;
  }
  return `${wd}, ${mon} ${now.getDate()}`;
}

export interface CalendarPanelProps {
  loc: Locale;
  palette: Palette;
  scale: number;
  focusedIdx: number | null; // 0=collapse, 1=prev, 2=next
  viewYear: number;
  viewMonth: number;
  collapsed: boolean;
  onToggleCollapse: () => void;
  onShiftMonth: (delta: number) => void;
}

export function CalendarPanel({
  loc,
  palette,
  scale,
  focusedIdx,
  viewYear,
  viewMonth,
  collapsed,
  onToggleCollapse,
  onShiftMonth,
}: CalendarPanelProps) {
  const s = (n: number) => Math.max(1, Math.round(n * scale));
  const t = STR[loc];
  const today = useMemo(() => new Date(), []);
  const [selected, setSelected] = useState(() => ({
    year: today.getFullYear(),
    month: today.getMonth(),
    day: today.getDate(),
  }));

  const cells = useMemo(() => buildGrid(viewYear, viewMonth), [viewYear, viewMonth]);
  const monthTitle =
    loc === "pt"
      ? `${t.calMonths[viewMonth]} de ${viewYear}`
      : `${t.calMonths[viewMonth]} ${viewYear}`;

  const iconBtnStyle = (focused: boolean) => ({
    appearance: "none" as const,
    width: `${s(34)}px`,
    height: `${s(34)}px`,
    minWidth: 0,
    minHeight: 0,
    padding: 0,
    margin: 0,
    borderRadius: `${s(6)}px`,
    border: focused ? `2px solid ${palette.accent}` : `1px solid ${palette.panelEdge}`,
    background: focused ? withAlpha(palette.accent, 0.2) : palette.card,
    color: palette.textTitle,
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
      id="alttab-calendar-panel"
      onClick={(ev) => ev.stopPropagation()}
      style={{
        position: "fixed",
        left: `${s(16)}px`,
        bottom: `${s(74)}px`,
        width: `${s(424)}px`,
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
          height: `${s(56)}px`,
          padding: `0 ${s(18)}px`,
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          borderBottom: collapsed ? "none" : `1px solid ${palette.panelEdge}`,
          flexShrink: 0,
          boxSizing: "border-box",
        }}
      >
        <span
          style={{
            color: palette.textName,
            fontSize: `${s(20)}px`,
            fontWeight: 500,
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          }}
        >
          {formatHeaderToday(today, loc)}
        </span>
        <button
          type="button"
          onClick={onToggleCollapse}
          style={iconBtnStyle(focusedIdx === 0)}
        >
          <ChevronIcon
            dir={collapsed ? "up" : "down"}
            color={palette.textTitle}
            size={s(20)}
          />
        </button>
      </div>

      {!collapsed && (
        <div
          style={{
            padding: `${s(14)}px ${s(18)}px ${s(18)}px ${s(18)}px`,
            overflowY: "auto",
            boxSizing: "border-box",
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              marginBottom: `${s(12)}px`,
            }}
          >
            <span
              style={{
                color: palette.textTitle,
                fontSize: `${s(22)}px`,
                fontWeight: 700,
              }}
            >
              {monthTitle}
            </span>
            <div style={{ display: "flex", alignItems: "center", gap: `${s(8)}px` }}>
              <button
                type="button"
                onClick={() => onShiftMonth(-1)}
                style={{
                  ...iconBtnStyle(focusedIdx === 1),
                  border:
                    focusedIdx === 1
                      ? `2px solid ${palette.accent}`
                      : "2px solid transparent",
                  background:
                    focusedIdx === 1 ? withAlpha(palette.accent, 0.2) : "transparent",
                }}
              >
                <span style={{ fontSize: `${s(14)}px`, lineHeight: 1 }}>▲</span>
              </button>
              <button
                type="button"
                onClick={() => onShiftMonth(1)}
                style={{
                  ...iconBtnStyle(focusedIdx === 2),
                  border:
                    focusedIdx === 2
                      ? `2px solid ${palette.accent}`
                      : "2px solid transparent",
                  background:
                    focusedIdx === 2 ? withAlpha(palette.accent, 0.2) : "transparent",
                }}
              >
                <span style={{ fontSize: `${s(14)}px`, lineHeight: 1 }}>▼</span>
              </button>
            </div>
          </div>

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(7, 1fr)",
              gap: `${s(4)}px`,
              marginBottom: `${s(6)}px`,
            }}
          >
            {t.calWd2.map((wd) => (
              <div
                key={wd}
                style={{
                  textAlign: "center",
                  color: palette.textMuted,
                  fontSize: `${s(17)}px`,
                  fontWeight: 500,
                  height: `${s(28)}px`,
                  lineHeight: `${s(28)}px`,
                }}
              >
                {wd}
              </div>
            ))}
          </div>

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(7, 1fr)",
              gap: `${s(6)}px ${s(4)}px`,
            }}
          >
            {cells.map((c) => {
              const isToday =
                c.year === today.getFullYear() &&
                c.month === today.getMonth() &&
                c.day === today.getDate();
              const isSel =
                c.year === selected.year &&
                c.month === selected.month &&
                c.day === selected.day;
              return (
                <button
                  key={`${c.year}-${c.month}-${c.day}`}
                  type="button"
                  onClick={() =>
                    setSelected({ year: c.year, month: c.month, day: c.day })
                  }
                  style={{
                    appearance: "none",
                    width: `${s(42)}px`,
                    height: `${s(42)}px`,
                    minWidth: 0,
                    minHeight: 0,
                    margin: "0 auto",
                    padding: 0,
                    borderRadius: "999px",
                    border:
                      !isToday && isSel
                        ? `2px solid ${palette.accent}`
                        : "2px solid transparent",
                    background: isToday ? palette.accent : "transparent",
                    color: isToday
                      ? "#ffffff"
                      : c.inMonth
                        ? palette.textTitle
                        : withAlpha(palette.textMuted, 0.55),
                    fontSize: `${s(19)}px`,
                    fontWeight: isToday ? 700 : 500,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    cursor: "pointer",
                    outline: "none",
                    boxSizing: "border-box",
                    fontVariantNumeric: "tabular-nums",
                  }}
                >
                  {c.day}
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
