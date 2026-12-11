"use client";

import { createContext, useContext, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import ErrorAlert from "@/components/ErrorAlert";

export interface SettingsIdentity {
  id: string | null;
  username: string;
  permissions: string[];
}

const SettingsIdentityContext = createContext<SettingsIdentity | null>(null);
export const SettingsIdentityProvider = SettingsIdentityContext.Provider;
export function useSettingsIdentity() {
  return useContext(SettingsIdentityContext);
}

/** Authentication is unavailable; keep the shared tabs usable without exposing protected data. */
export function SettingsAccessGate({ children }: { children: ReactNode }) {
  const identity = useSettingsIdentity();
  const router = useRouter();
  if (identity === null) return <LoadingSkeleton />;
  if (identity.id === null && identity.permissions.length === 0) {
    return <div className="card panel"><ErrorAlert message="Your account information could not be loaded. Sign in again to continue." /><button className="btn btn-secondary mt-3" type="button" onClick={() => router.push("/login")}>Sign in</button></div>;
  }
  return children;
}
