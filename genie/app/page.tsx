import { redirect } from 'next/navigation';
import GenieApp from '@/components/GenieApp';
import { getProfile, getToken } from '@/lib/backend';

export const dynamic = 'force-dynamic';

export default async function Home() {
  const token = await getToken();
  if (!token) redirect('/login');
  const profile = await getProfile(token);
  if (!profile) redirect('/login');
  return <GenieApp profile={profile} />;
}
