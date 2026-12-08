import { PageHeader } from "@/components/layout/page-header";
import { OrganizationSettings } from "@/features/organizations/organization-settings";

export default function SettingsPage() {
  return (
    <>
      <PageHeader title="Settings" description="Your organization and account." />
      <OrganizationSettings />
    </>
  );
}
