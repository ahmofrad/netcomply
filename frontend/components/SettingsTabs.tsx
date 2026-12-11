"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, type KeyboardEvent } from "react";
import { useSettingsIdentity } from "@/components/SettingsAccess";
import { activeSettingsTab, visibleSettingsTabs } from "@/lib/settingsNavigation";

/** Linked route tabs preserve URLs, reloads, and the browser back button. */
export default function SettingsTabs() {
  const pathname = usePathname();
  const router = useRouter();
  const identity = useSettingsIdentity();
  const tabsRef = useRef<HTMLElement>(null);
  const keyboardNavigation = useRef(false);
  const tabs = visibleSettingsTabs(identity?.permissions ?? []);
  const active = activeSettingsTab(pathname);

  useEffect(() => {
    if (!keyboardNavigation.current || identity === null) return;
    // Next.js route transitions reset focus to the document. Preserve the
    // keyboard tab pattern by returning focus to the newly active section.
    const frame = window.requestAnimationFrame(() => {
      document.getElementById(`settings-tab-${active.href.split("/").pop()}`)?.focus();
      keyboardNavigation.current = false;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [pathname, identity, active.href]);

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    const keys = ["ArrowLeft", "ArrowRight", "Home", "End"];
    if (!keys.includes(event.key) || tabs.length === 0) return;
    const focused = event.target instanceof Element ? event.target.closest("a") : null;
    const current = tabs.findIndex((tab) => tab.href === focused?.getAttribute("href"));
    if (current < 0) return;
    event.preventDefault();
    const next = event.key === "Home" ? 0
      : event.key === "End" ? tabs.length - 1
        : event.key === "ArrowRight" ? (current + 1) % tabs.length
          : (current - 1 + tabs.length) % tabs.length;
    tabsRef.current?.querySelectorAll("a")[next]?.focus();
    keyboardNavigation.current = true;
    router.push(tabs[next].href);
  }

  return (
    <nav className="tabs settings-tabs" ref={tabsRef} onKeyDown={onKeyDown} aria-label="Settings sections">
      {tabs.map((tab) => (
        <Link
          className={`tab${active?.href === tab.href ? " active" : ""}`}
          href={tab.href}
          key={tab.href}
          aria-current={active?.href === tab.href ? "page" : undefined}
          id={`settings-tab-${tab.href.split("/").pop()}`}
          tabIndex={active?.href === tab.href || (!active && tab.href === "/settings") ? 0 : -1}
        >{tab.label}</Link>
      ))}
    </nav>
  );
}
