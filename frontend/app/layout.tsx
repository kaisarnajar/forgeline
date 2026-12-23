import type { Metadata } from "next";
import { Inter } from "next/font/google";
import Script from "next/script";
// The order matters: a later file wins over an earlier one.
import "./styles/theme.css";
import "./styles/base.css";
import "./styles/header.css";
import "./styles/sidebar.css";
import "./styles/chat.css";
import "./styles/markdown.css";
import "./styles/plan.css";
import "./styles/composer.css";
import "./styles/approvals.css";
import "./styles/inspector.css";
import "./styles/panel.css";
import "./styles/settings.css";
import "./styles/documents.css";
import "./styles/memory.css";
import "./styles/feedback.css";
import { THEME_SCRIPT } from "./theme";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });

export const metadata: Metadata = {
  title: "Forgeline",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // suppressHydrationWarning: the theme script sets data-theme before React loads.
    <html lang="en" className={inter.variable} suppressHydrationWarning>
      <head>
        <Script id="theme" strategy="beforeInteractive">
          {THEME_SCRIPT}
        </Script>
      </head>
      {/* suppressHydrationWarning: extensions may add attributes to <body> before React loads. */}
      <body suppressHydrationWarning>{children}</body>
    </html>
  );
}
