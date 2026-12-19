export type Theme = "light" | "dark" | "system";

export const THEME_KEY = "forgeline.theme"; // localStorage: the theme picked in Settings

// Also inlined in layout.tsx, so the page is painted in the right theme before React loads.
export const THEME_SCRIPT = `try{var t=localStorage.getItem("${THEME_KEY}");if(t!=="light"&&t!=="dark")t=matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light";document.documentElement.dataset.theme=t}catch(e){}`;

export function savedTheme(): Theme {
  const theme = localStorage.getItem(THEME_KEY);
  return theme === "light" || theme === "dark" ? theme : "system";
}

export function applyTheme(theme: Theme) {
  const dark = theme === "dark" || (theme === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

export function saveTheme(theme: Theme) {
  if (theme === "system") localStorage.removeItem(THEME_KEY);
  else localStorage.setItem(THEME_KEY, theme);
  applyTheme(theme);
}

// With "System", follow the computer when it switches between light and dark.
export function followSystemTheme() {
  const query = matchMedia("(prefers-color-scheme: dark)");
  const onChange = () => applyTheme(savedTheme());
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}
