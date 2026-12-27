import type { Metadata, Viewport } from "next";
import { Instrument_Serif, Manrope } from "next/font/google";
import { AuthProvider } from "./lib/auth";
import "./globals.css";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

// UI text: clean geometric sans. Headlines: refined serif for the premium feel.
const manrope = Manrope({
  variable: "--font-manrope",
  subsets: ["latin"],
});

const instrumentSerif = Instrument_Serif({
  variable: "--font-instrument",
  subsets: ["latin"],
  weight: "400",
});

export const metadata: Metadata = {
  title: "JARVIS",
  description: "A personal assistant specially configured and trained by PUNITH J for budgeting, assignments, events, recovery, and routines.",
  applicationName: "JARVIS",
  authors: [{ name: "PUNITH J" }],
  icons: {
    icon: `${basePath}/jarvis-icon-192.png`,
    shortcut: `${basePath}/jarvis-icon-192.png`,
    apple: `${basePath}/apple-touch-icon.png`,
  },
  appleWebApp: {
    capable: true,
    statusBarStyle: "black-translucent",
    title: "JARVIS",
  },
};

// Colours the browser bar / status bar to match the glass backdrop.
export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: dark)", color: "#0c0905" },
    { media: "(prefers-color-scheme: light)", color: "#fbf3e2" },
  ],
  // viewport-fit=cover lets CSS env(safe-area-inset-*) variables work on
  // iOS Safari so the bottom dock and composer are never clipped by the
  // home indicator on notched / Dynamic Island iPhones.
  viewportFit: "cover",
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html
      lang="en"
      className={`${manrope.variable} ${instrumentSerif.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col">
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}