import type { MetadataRoute } from "next";

export const dynamic = "force-static";

export default function manifest(): MetadataRoute.Manifest {
  const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

  return {
    id: `${basePath}/`,
    name: "JARVIS — Personal Assistant",
    short_name: "JARVIS",
    description: "A personal assistant specially configured and trained by PUNITH J for budgeting, assignments, events, recovery, and routines.",
    start_url: `${basePath}/`,
    scope: `${basePath}/`,
    display: "standalone",
    orientation: "portrait",
    background_color: "#0c0905",
    theme_color: "#0c0905",
    categories: ["productivity", "utilities"],
    icons: [
      { src: `${basePath}/jarvis-icon-192.png`, sizes: "192x192", type: "image/png", purpose: "any" },
      { src: `${basePath}/jarvis-icon-512.png`, sizes: "512x512", type: "image/png", purpose: "any" },
      { src: `${basePath}/jarvis-icon-maskable-512.png`, sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
}
