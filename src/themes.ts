import type { Palette, ThemeMode } from "./types";

function parseHex(hex: string): [number, number, number] {
  const clean = hex.replace("#", "");
  return [
    parseInt(clean.slice(0, 2), 16),
    parseInt(clean.slice(2, 4), 16),
    parseInt(clean.slice(4, 6), 16),
  ];
}

function toHex(r: number, g: number, b: number): string {
  const clamp = (n: number) => Math.max(0, Math.min(255, Math.round(n)));
  return (
    "#" +
    [clamp(r), clamp(g), clamp(b)]
      .map((v) => v.toString(16).padStart(2, "0"))
      .join("")
  );
}

function mixHex(c1: string, c2: string, t: number): string {
  const a = parseHex(c1);
  const b = parseHex(c2);
  return toHex(
    a[0] * t + b[0] * (1 - t),
    a[1] * t + b[1] * (1 - t),
    a[2] * t + b[2] * (1 - t),
  );
}

export function withAlpha(hex: string, alpha: number): string {
  if (!hex.startsWith("#") || hex.length !== 7) return hex;
  const [r, g, b] = parseHex(hex);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function normColorAlpha(raw: string): [string, number] | null {
  if (!raw) return null;
  const v = raw.trim().toLowerCase();
  if (v === "white") return ["#ffffff", 1];
  if (v === "black") return ["#000000", 1];
  const hex3 = /^#([0-9a-f]{3})$/.exec(v);
  if (hex3) {
    const s = hex3[1];
    return [`#${s[0]}${s[0]}${s[1]}${s[1]}${s[2]}${s[2]}`, 1];
  }
  const hex6 = /^#([0-9a-f]{6})([0-9a-f]{2})?$/.exec(v);
  if (hex6) {
    const a = hex6[2] ? parseInt(hex6[2], 16) / 255 : 1;
    return [`#${hex6[1]}`, a];
  }
  const rgb = /^rgba?\(([^)]+)\)$/.exec(v);
  if (rgb) {
    const parts = rgb[1].split(",").map((p) => p.trim());
    if (parts.length < 3) return null;
    const nums = parts.slice(0, 3).map((p) => {
      const n = parseFloat(p);
      return p.endsWith("%") ? Math.round((n / 100) * 255) : Math.round(n);
    });
    if (nums.some((n) => Number.isNaN(n))) return null;
    let a = 1;
    if (parts.length > 3) {
      const rawA = parseFloat(parts[3]);
      if (!Number.isNaN(rawA)) a = parts[3].endsWith("%") ? rawA / 100 : rawA;
    }
    return [toHex(nums[0], nums[1], nums[2]), Math.max(0, Math.min(1, a))];
  }
  return null;
}

function derivePalette(
  bg: string,
  panel: string,
  panelEdge: string,
  card: string,
  cardEdge: string,
  accent: string,
  textTitle: string,
  textName: string,
  textSel: string,
  textMuted: string,
): Palette {
  return {
    backdrop: "rgba(10, 14, 22, 0.45)",
    bg,
    panel,
    panelEdge,
    card,
    cardEdge,
    accent,
    textTitle,
    textName,
    textSel,
    textMuted,
    selRow: mixHex(accent, panel, 0.38),
    cardSel: mixHex(accent, card, 0.25),
    closeBg: "#b3262e",
    closeArmedBg: "#e5484d",
  };
}

export const PRESETS: Record<Exclude<ThemeMode, "steam">, Palette> = {
  midnight: derivePalette(
    "#101216",
    "#23262f",
    "#4a5064",
    "#1d2027",
    "#3a3f4d",
    "#6ea8ff",
    "#e8eaf0",
    "#c9cedb",
    "#ffffff",
    "#8a90a3",
  ),
  green: derivePalette(
    "#0a1410",
    "#14231b",
    "#2e4a3a",
    "#101d16",
    "#274434",
    "#3ddc84",
    "#eafff3",
    "#cfe8d8",
    "#ffffff",
    "#8fae9c",
  ),
  purple: derivePalette(
    "#140f1e",
    "#221831",
    "#453058",
    "#1a1226",
    "#38264a",
    "#a259ff",
    "#f5efff",
    "#ddd0f2",
    "#ffffff",
    "#a695c4",
  ),
  amber: derivePalette(
    "#171006",
    "#261a0c",
    "#54401f",
    "#1f150a",
    "#423118",
    "#ffb000",
    "#fff6e0",
    "#f2dfba",
    "#ffffff",
    "#bfae8e",
  ),
  contrast: derivePalette(
    "#000000",
    "#0a0a0a",
    "#f5f5f5",
    "#050505",
    "#8a8a8a",
    "#00e5ff",
    "#ffffff",
    "#f0f0f0",
    "#ffffff",
    "#c8c8c8",
  ),
};

export function resolvePalette(
  theme: ThemeMode,
  themeOverride: boolean,
  win: Window | null,
): Palette {
  const base = theme !== "steam" ? PRESETS[theme] || PRESETS.midnight : PRESETS.midnight;
  if (theme !== "steam" && themeOverride) {
    return { ...base, panel: withAlpha(base.panel, 0.94) };
  }

  const p: Palette = { ...base };
  let derived = true;
  try {
    const doc = win?.document || document;
    const cs = (win || window).getComputedStyle(doc.documentElement);
    const get = (name: string) => cs.getPropertyValue(name).trim();
    const take = (key: keyof Palette, ...names: string[]) => {
      for (const name of names) {
        const parsed = normColorAlpha(get(name));
        if (parsed) {
          p[key] = parsed[0];
          return;
        }
      }
    };

    take("accent", "--virtualmenu-accent", "--color-accent-8", "--color-accent-9");
    take("panel", "--color-greyneutral-6");
    take("panelEdge", "--color-greyneutral-8");
    take("card", "--color-greyneutral-4");
    take("cardEdge", "--color-greyneutral-7");
    take("bg", "--color-greyneutral-2");
    take("textTitle", "--color-text-light-title");
    take("textName", "--color-text-light-subtitle");
    take("textMuted", "--color-text-body-description");

    const tint = normColorAlpha(get("--glassui-tint"));
    const fill = normColorAlpha(get("--glassui-fill"));
    const fillFocus = normColorAlpha(get("--glassui-fill-focus"));
    const edge = normColorAlpha(get("--glassui-edge"));
    const line = normColorAlpha(get("--glassui-line"));

    if (tint || fill || fillFocus || edge || line) {
      if (tint) p.panel = mixHex(tint[0], p.bg, tint[1]);
      if (edge) p.panelEdge = mixHex(edge[0], p.panel, edge[1]);
      if (fill) p.card = mixHex(fill[0], p.panel, fill[1]);
      if (line) p.cardEdge = mixHex(line[0], p.panel, line[1]);
      if (fillFocus) {
        p.cardSel = mixHex(fillFocus[0], p.panel, fillFocus[1]);
        p.selRow = p.cardSel;
        derived = false;
      }
      p.accent = mixHex("#ffffff", p.panel, 0.65);
    }
  } catch {
    // fallback to base preset
  }

  if (derived) {
    p.selRow = mixHex(p.accent, p.panel, 0.38);
    p.cardSel = mixHex(p.accent, p.card, 0.25);
  }
  p.panel = withAlpha(p.panel, 0.94);
  return p;
}

/**
 * Scale factor relative to the v0.2.5 1280x800 design canvas so Steam Big
 * Picture's DPR scaling (e.g. 854x534 @ dpr=1.5 handheld) renders at crisp
 * 1:1 physical proportions instead of overflowing.
 */
export function computeUiScale(win: Window | null): number {
  const w = win || window;
  const vw = w?.innerWidth || 1280;
  const vh = w?.innerHeight || 800;
  return Math.max(0.5, Math.min(1, Math.min(vw / 1280, vh / 800)));
}
