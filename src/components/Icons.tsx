export function VolumeIcon({
  volume,
  muted,
  color,
  size = 24,
}: {
  volume: number;
  muted: boolean;
  color: string;
  size?: number;
}) {
  const showMuted = muted || volume <= 0;
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none">
      <path d="M4 9.2H8.1L13 5V19L8.1 14.8H4V9.2Z" fill={color} />
      {showMuted ? (
        <>
          <line x1="16" y1="9" x2="21" y2="15" stroke={color} strokeWidth="2.2" strokeLinecap="round" />
          <line x1="21" y1="9" x2="16" y2="15" stroke={color} strokeWidth="2.2" strokeLinecap="round" />
        </>
      ) : (
        <>
          {volume >= 1 && (
            <path d="M16 9.2C17.2 10.7 17.2 13.3 16 14.8" stroke={color} strokeWidth="2" strokeLinecap="round" />
          )}
          {volume >= 50 && (
            <path d="M18.6 6.6C21.2 9.7 21.2 14.3 18.6 17.4" stroke={color} strokeWidth="2" strokeLinecap="round" />
          )}
        </>
      )}
    </svg>
  );
}

export function BluetoothIcon({
  color,
  size = 22,
}: {
  color: string;
  size?: number;
}) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none">
      <path
        d="M6.5 7.5L17.5 16.5L12 21V3L17.5 7.5L6.5 16.5"
        stroke={color}
        strokeWidth="2.1"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function WifiIcon({
  enabled,
  color,
  size = 22,
}: {
  enabled: boolean;
  color: string;
  size?: number;
}) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" style={{ opacity: enabled ? 1 : 0.45 }}>
      <path d="M2.5 9.2C7.8 4.4 16.2 4.4 21.5 9.2" stroke={color} strokeWidth="2" strokeLinecap="round" />
      <path d="M6 12.8C9.4 9.7 14.6 9.7 18 12.8" stroke={color} strokeWidth="2" strokeLinecap="round" />
      <path d="M9.4 16.3C10.9 15 13.1 15 14.6 16.3" stroke={color} strokeWidth="2" strokeLinecap="round" />
      <circle cx="12" cy="19.3" r="1.4" fill={color} />
    </svg>
  );
}

export function BatteryIcon({
  percent,
  charging,
  plugged,
  color,
  accent,
  scale = 1,
}: {
  percent: number;
  charging: boolean;
  plugged: boolean;
  color: string;
  accent: string;
  scale?: number;
}) {
  const s = (n: number) => Math.max(1, Math.round(n * scale));
  const clamped = Math.max(0, Math.min(100, Math.round(percent)));
  const fillW = Math.round((clamped / 100) * 32);
  const fillColor = clamped <= 15 && !charging ? "#e5484d" : color;

  return (
    <div style={{ display: "flex", alignItems: "center", gap: `${s(8)}px` }}>
      <div style={{ display: "flex", alignItems: "center", gap: `${s(3)}px` }}>
        {charging ? (
          <svg width={s(16)} height={s(18)} viewBox="0 0 16 18" fill="none">
            <path d="M9.5 1L2 10H7.5L6.5 17L14 8H8.5L9.5 1Z" fill={accent} />
          </svg>
        ) : plugged ? (
          <svg width={s(16)} height={s(16)} viewBox="0 0 18 18" fill="none">
            <path
              d="M3 9.5L7.2 13.5L15 5"
              stroke={accent}
              strokeWidth="2.8"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        ) : null}
        <span style={{ color, fontSize: `${s(20)}px`, fontWeight: 500, fontVariantNumeric: "tabular-nums" }}>
          {clamped}%
        </span>
      </div>
      <svg width={s(46)} height={s(24)} viewBox="0 0 46 24" fill="none">
        <rect x="1.5" y="2" width="38" height="20" rx="2.5" stroke={color} strokeWidth="2" />
        <rect x="40.5" y="7.5" width="4" height="9" rx="1" fill={color} />
        <rect x="4.5" y="5" width={fillW} height="14" rx="1" fill={fillColor} />
      </svg>
    </div>
  );
}

export function CheckIcon({ color, size = 18 }: { color: string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" style={{ flexShrink: 0 }}>
      <path
        d="M3 9.5L7 13.5L15 5"
        stroke={color}
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function ChevronIcon({
  dir,
  color,
  size = 18,
}: {
  dir: "up" | "down" | "left" | "right";
  color: string;
  size?: number;
}) {
  const rot =
    dir === "up" ? 180 : dir === "left" ? 90 : dir === "right" ? -90 : 0;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 18 18"
      fill="none"
      style={{ transform: `rotate(${rot}deg)`, flexShrink: 0 }}
    >
      <path
        d="M4.5 6.75L9 11.25L13.5 6.75"
        stroke={color}
        strokeWidth="2.2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
