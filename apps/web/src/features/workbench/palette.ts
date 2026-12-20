// The server-rendered CSS variables and Ant Design portals share one palette.
export const palette = {
  "bg-canvas": "#f6f8f7", "bg-sidebar": "#ffffff", "bg-surface": "#ffffff",
  "bg-elevated": "#f1f6f3", "bg-hover": "#e7f2ec", "bg-inset": "#f7faf8",
  "border-subtle": "rgba(15, 34, 26, 0.10)", "border-strong": "rgba(15, 34, 26, 0.20)",
  "border-active": "rgba(5, 150, 105, 0.38)",
  "text-primary": "#0f1f18", "text-secondary": "#475c52", "text-muted": "#53695f",
  "brand-primary": "#047e59", "brand-highlight": "#046347", "brand-on": "#ffffff",
  "brand-primary-soft": "#e1f5ec", "brand-violet": "#6951a2",
  "status-success": "#047857", "status-warning": "#9b490b", "status-danger": "#c72727",
  "stage": "#e9efeb", "grid": "#cbd8d0",
} as const;

export const paletteStyles = ":root{" + Object.entries(palette)
  .map(([key, value]) => "--vw-" + key + ":" + value).join(";") + "}";

export const designTokens = {
  colorPrimary: palette["brand-primary"], colorPrimaryHover: "#047052", colorPrimaryActive: "#065f46",
  colorInfo: palette["brand-primary"], colorLink: palette["brand-highlight"],
  colorBgBase: palette["bg-surface"], colorBgLayout: palette["bg-canvas"],
  colorBgContainer: palette["bg-surface"], colorBgElevated: palette["bg-surface"],
  colorBgMask: "rgba(20, 54, 43, .22)",
  colorBorder: palette["border-strong"], colorBorderSecondary: palette["border-subtle"],
  colorText: palette["text-primary"], colorTextSecondary: palette["text-secondary"],
  colorTextDisabled: palette["text-muted"], colorBgContainerDisabled: palette["bg-elevated"],
  colorTextPlaceholder: palette["text-muted"], colorSuccess: palette["status-success"],
  colorWarning: palette["status-warning"], colorError: palette["status-danger"],
  fontFamily: 'system-ui, "PingFang SC", "Noto Sans SC", sans-serif',
  borderRadius: 9, controlHeight: 34,
};
