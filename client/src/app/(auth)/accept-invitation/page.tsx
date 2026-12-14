import { AcceptInvitation } from "./accept-invitation";

export const metadata = {
  title: "Accept an invitation",
  referrer: "no-referrer",
  robots: { index: false, follow: false },
};

export default function AcceptInvitationPage() {
  return <AcceptInvitation />;
}
