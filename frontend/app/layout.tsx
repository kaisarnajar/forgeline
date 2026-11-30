import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Forgeline",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      {/* Browser extensions sometimes add attributes to <body> before React loads.
          This ignores attribute mismatches on <body> only, not its children. */}
      <body suppressHydrationWarning>{children}</body>
    </html>
  );
}
