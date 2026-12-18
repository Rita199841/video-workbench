import type { Mode } from "./shell";

// Both the server-rendered root variables (including portal content) and
// ConfigProvider consume the same concrete colors.
export const palette = {
  dark: {
    "bg-canvas": "#060b09", "bg-sidebar": "#0c1511", "bg-surface": "rgba(14, 25, 20, 0.78)",
    "bg-elevated": "#13221c", "bg-hover": "#182e25", "bg-inset": "#09120e",
    "border-subtle": "rgba(214, 236, 226, 0.14)", "border-strong": "rgba(214, 236, 226, 0.24)",
    "border-active": "rgba(134, 239, 192, 0.36)",
    "text-primary": "#f3f7f5", "text-secondary": "rgba(214, 232, 224, 0.68)", "text-muted": "#93a89d",
    "brand-primary": "#34d399", "brand-highlight": "#6ee7b7", "brand-on": "#042318",
    "brand-primary-soft": "rgba(52, 211, 153, .115)", "brand-violet": "#c5b5fa",
    "status-success": "#6ee7b7", "status-warning": "#e2b857", "status-danger": "#f87171",
    "glow": "rgba(52, 211, 153, 0.055)", "stage": "#050b09", "grid": "#1b2923",
  },
  light: {
    "bg-canvas": "#f5f8f6", "bg-sidebar": "#ffffff", "bg-surface": "#ffffff",
    "bg-elevated": "#f0f5f2", "bg-hover": "#e6f0eb", "bg-inset": "#f7faf8",
    "border-subtle": "rgba(15, 34, 26, 0.10)", "border-strong": "rgba(15, 34, 26, 0.18)",
    "border-active": "rgba(5, 150, 105, 0.38)",
    "text-primary": "#0f1f18", "text-secondary": "#475c52", "text-muted": "#596f65",
    "brand-primary": "#059669", "brand-highlight": "#046347", "brand-on": "#ffffff",
    "brand-primary-soft": "#e1f5ec", "brand-violet": "#6951a2",
    "status-success": "#047857", "status-warning": "#b45309", "status-danger": "#dc2626",
    "glow": "transparent", "stage": "#e9efeb", "grid": "#cbd8d0",
  },
} as const;

export const paletteStyles = (["dark", "light"] as const).map(mode =>
  "html[data-theme=" + mode + "]{" + Object.entries(palette[mode])
    .map(([key, value]) => "--vw-" + key + ":" + value).join(";") + "}"
).join("\n");

export function designTokens(mode: Mode) {
  const c = palette[mode];
  return {
    colorPrimary: c["brand-primary"], colorPrimaryHover: mode === "dark" ? "#6ee7b7" : "#047857",
    colorPrimaryActive: mode === "dark" ? "#10b981" : "#065f46",
    colorInfo: c["brand-primary"], colorLink: c["brand-highlight"],
    colorBgBase: c["bg-canvas"], colorBgLayout: c["bg-canvas"],
    colorBgContainer: c["bg-sidebar"], colorBgElevated: c["bg-elevated"],
    colorBorder: c["border-strong"], colorBorderSecondary: c["border-subtle"],
    colorText: c["text-primary"], colorTextSecondary: c["text-secondary"],
    colorTextPlaceholder: c["text-muted"], colorSuccess: c["status-success"],
    colorWarning: c["status-warning"], colorError: c["status-danger"],
    fontFamily: 'system-ui, "PingFang SC", "Noto Sans SC", sans-serif',
    borderRadius: 9, controlHeight: 34,
  };
}
