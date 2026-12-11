import { redirect } from "next/navigation";

/** Legacy admin route; the page now lives under Settings. Server redirect keeps old deep links working. */
export default function CredentialsPage() {
  redirect("/settings/credentials");
}
