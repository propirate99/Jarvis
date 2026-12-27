"use client";

import { useEffect, useRef, useState } from "react";

interface InstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
}

export function InstallAppButton() {
  const [installPrompt, setInstallPrompt] = useState<InstallPromptEvent | null>(null);
  const [installed, setInstalled] = useState(false);
  const [showHelp, setShowHelp] = useState(false);
  const [isIOS, setIsIOS] = useState(false);
  const [promptFailed, setPromptFailed] = useState(false);
  const helpRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!showHelp) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setShowHelp(false);
    };
    const onPointerDown = (event: PointerEvent) => {
      if (helpRef.current && !helpRef.current.contains(event.target as Node)) {
        setShowHelp(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("pointerdown", onPointerDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("pointerdown", onPointerDown);
    };
  }, [showHelp]);

  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      setInstalled(
        window.matchMedia("(display-mode: standalone)").matches ||
          (navigator as Navigator & { standalone?: boolean }).standalone === true
      );
      setIsIOS(
        /iphone|ipad|ipod/i.test(navigator.userAgent) ||
          (/macintosh/i.test(navigator.userAgent) && navigator.maxTouchPoints > 1)
      );
    });

    const handleBeforeInstallPrompt = (event: Event) => {
      event.preventDefault();
      setInstallPrompt(event as InstallPromptEvent);
    };
    const handleAppInstalled = () => setInstalled(true);

    window.addEventListener("beforeinstallprompt", handleBeforeInstallPrompt);
    window.addEventListener("appinstalled", handleAppInstalled);
    return () => {
      window.cancelAnimationFrame(frame);
      window.removeEventListener("beforeinstallprompt", handleBeforeInstallPrompt);
      window.removeEventListener("appinstalled", handleAppInstalled);
    };
  }, []);

  async function install() {
    if (!installPrompt) {
      setShowHelp(true);
      return;
    }

    try {
      await installPrompt.prompt();
      const choice = await installPrompt.userChoice;
      if (choice.outcome === "accepted") setInstalled(true);
      setInstallPrompt(null);
    } catch {
      setPromptFailed(true);
      setShowHelp(true);
    }
  }

  if (installed) return null;

  return (
    <>
      <button type="button" className="pill install-button" onClick={() => void install()} aria-label="Install JARVIS app">
        Install
      </button>
      {showHelp && (
        <div ref={helpRef} className="install-help" role="dialog" aria-label="Install JARVIS">
          <button type="button" className="install-help-close" onClick={() => setShowHelp(false)} aria-label="Close install instructions">
            ×
          </button>
          <strong>Install JARVIS</strong>
          <p>
            {promptFailed
              ? "The install prompt could not open. "
              : ""}
            {isIOS
              ? "In Safari, tap Share, then choose Add to Home Screen."
              : "Use your browser menu or address bar and choose Install app or Add to Home Screen."}
          </p>
        </div>
      )}
    </>
  );
}
