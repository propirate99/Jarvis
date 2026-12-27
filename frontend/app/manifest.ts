import type { MetadataRoute } from "next";

export const dynamic = "force-static";

export default function manifest(): MetadataRoute.Manifest {
  return {
    id: "/",
    name: "JARVIS — Personal Assistant",
    short_name: "JARVIS",
    description: "A personal assistant specially configured and trained by PUNITH J for budgeting, assignments, events, recovery, and routines.",
    start_url: "/",
    scope: "/",
    display: "standalone",
    orientation: "portrait",
    background_color: "#070b14",
    theme_color: "#0a1020",
    categories: ["productivity", "utilities"],
    icons: [
      { src: "/jarvis-icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/jarvis-icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/jarvis-icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
}
