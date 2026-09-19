import { createClient } from "@/lib/supabase/server";

export default async function DashboardPage() {
  const supabase = await createClient();
  const { data: { session } } = await supabase.auth.getSession();

  return (
    <div className="space-y-6">
      <h2 className="text-xl font-semibold">Today</h2>
      <p className="text-gray-400">Dashboard will load meal data from the API.</p>
      <p className="text-gray-600 text-sm">Session active: {session ? "yes" : "no"}</p>
    </div>
  );
}
