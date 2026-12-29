const PATHS = {
  plus: "M12 5v14M5 12h14",
  inspect: "M3 12h4l3-8 4 16 3-8h4",
  memory: "M12 3l9 5-9 5-9-5 9-5zM3 13l9 5 9-5",
  documents: "M14 3H7a2 2 0 00-2 2v14a2 2 0 002 2h10a2 2 0 002-2V8l-5-5zM14 3v5h5M9 13h6M9 17h6",
  settings: "M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4",
  feedback: "M21 12a8 8 0 01-11.6 7.1L4 20l1-4.3A8 8 0 1121 12z",
  pin: "M9 4h6l-1 6 3 3H7l3-3-1-6M12 13v7",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",
  attach: "M21 11.5l-8.6 8.6a5 5 0 01-7.1-7.1l8.6-8.6a3.3 3.3 0 014.7 4.7l-8.6 8.6a1.7 1.7 0 01-2.4-2.4l7.9-7.9",
  microphone: "M12 3a3 3 0 00-3 3v5a3 3 0 006 0V6a3 3 0 00-3-3zM5 11a7 7 0 0014 0M12 18v3",
  send: "M12 19V5M5 12l7-7 7 7",
  copy: "M8 8h11v11H8zM16 8V5H5v11h3",
  check: "M5 12l5 5 9-10",
  close: "M6 6l12 12M18 6L6 18",
  menu: "M4 7h16M4 12h16M4 17h16",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  down: "M12 5v14M5 12l7 7 7-7",
  search: "M11 18a7 7 0 100-14 7 7 0 000 14zM20 20l-4-4",
};

export type IconName = keyof typeof PATHS;

export default function Icon({ name, size = 16, strokeWidth = 1.8 }: { name: IconName; size?: number; strokeWidth?: number }) {
  return (
    <svg className="icon" viewBox="0 0 24 24" width={size} height={size} aria-hidden="true">
      <path d={PATHS[name]} fill="none" stroke="currentColor" strokeWidth={strokeWidth} strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
