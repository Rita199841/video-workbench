const icons = {
  home: "M3 4h7v7H3z M14 4h7v4h-7z M3 15h7v5H3z M14 12h7v8h-7z",
  agent: "M5 5h6v6H5z M14 14h6v6h-6z M8 11v4q0 2 2 2h4 M17 3v6 M14 6h6",
  research: "M12 3a8 8 0 1 0 .1 0 M18 17l4 4 M9 13l3-4 2 2 3-4",
  mix: "M5 5a3 3 0 1 0 .1 0 M5 14a3 3 0 1 0 .1 0 M7.5 10L20 20 M7.5 15L20 4",
  clone: "M8 7h11a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2 M3 16V5a2 2 0 0 1 2-2h11 M12 11l4 3-4 3z",
  assets: "M3 7V5a1 1 0 0 1 1-1h5l2 3h9a1 1 0 0 1 1 1v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z M3 10h18",
  titles: "M4 7V4h16v3 M12 4v16 M8 20h8",
  scripts: "M5 3h10l4 4v14H5z M14 3v5h5 M9 12h6 M9 16h5",
  audio: "M3 10v4 M7.5 6v12 M12 3v18 M16.5 8v8 M21 10v4",
  publish: "M3 11L21 3l-7 18-3-7z M11 14L21 3",
  ledger: "M4 6l13-3v4 M5 7h15v13H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2 M20 12h-6v4h6",
  analytics: "M4 3v17h17 M8 15v-4 M13 15V5 M18 15V8",
  configure: "M3 7h6m4 0h8 M3 17h11m4 0h3 M11 5a2 2 0 1 0 .1 0 M16 15a2 2 0 1 0 .1 0",
  menu: "M3 5h18 M3 12h18 M3 19h18",
  collapse: "M3 4h18v16H3z M9 4v16 M16 9l-3 3 3 3",
  expand: "M3 4h18v16H3z M9 4v16 M14 9l3 3-3 3",
  close: "M6 6l12 12 M18 6L6 18", plus: "M5 12h14 M12 5v14",
  switchView: "M3 8h17l-4-4M21 16H4l4 4",
  logout: "M10 4H4v16h6 M9 12h12 M17 8l4 4-4 4",
  moon: "M21 14a9 9 0 0 1-11-11 9.2 9.2 0 1 0 11 11z",
  sun: "M12 7a5 5 0 1 0 .1 0 M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
  project: "M3 7l9-4 9 4-9 4z M3 12l9 4 9-4 M3 17l9 4 9-4",
};

export function ShellIcon({ name }: { name: keyof typeof icons }) {
  return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={icons[name]} />
  </svg>;
}
