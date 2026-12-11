"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { SettingsAccessGate, SettingsIdentityProvider, type SettingsIdentity } from "@/components/SettingsAccess";
import PageHeader from "@/components/PageHeader";
import SettingsTabs from "@/components/SettingsTabs";
import { api } from "@/lib/api";
import { settingsSectionFor } from "@/lib/settingsNavigation";

/** Shared settings chrome persists while the selected route loads. */
export default function SettingsLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [identity, setIdentity] = useState<SettingsIdentity | null>(null);
  const section = settingsSectionFor(pathname);

  useEffect(() => {
    let active = true;
    setIdentity(null);
    void api.me().then((value) => { if (active) setIdentity(value); }).catch(() => { if (active) setIdentity({ id: null, username: "", permissions: [] }); });
    return () => { active = false; };
  }, [pathname]);

  return (
    <SettingsIdentityProvider value={identity}>
      <PageHeader title={section.title} subtitle={section.subtitle} />
      <SettingsTabs />
      <div className="settings-panel">
        <SettingsAccessGate>{children}</SettingsAccessGate>
      </div>
    </SettingsIdentityProvider>
  );
}
