import Link from "next/link";
import { redirect } from "next/navigation";
import { createClient } from "@/lib/supabase/server";
import SignOutButton from "@/components/SignOutButton";

export default async function AuthenticatedLayout({ children }: { children: React.ReactNode }) {
  const supabase = await createClient();
  const { data: { user } } = await supabase.auth.getUser();

  if (!user) {
    redirect("/login");
  }

  return (
    <div className="min-h-screen bg-gray-950 text-white">
      <nav className="border-b border-gray-800 px-6 py-4 flex items-center justify-between">
        <h1 className="text-lg font-bold">Log-AI</h1>
        <div className="flex items-center gap-6 text-sm text-gray-400">
          <Link href="/episodes" className="hover:text-white">Episodes</Link>
          <Link href="/capture" className="hover:text-white">Capture</Link>
          <Link href="/dashboard" className="hover:text-white">Dashboard</Link>
          <Link href="/meals" className="hover:text-white">Meals</Link>
          <Link href="/history" className="hover:text-white">History</Link>
          <SignOutButton />
        </div>
      </nav>
      <main className="max-w-4xl mx-auto p-6">{children}</main>
    </div>
  );
}
