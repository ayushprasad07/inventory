"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import axios from "axios";
import {
  AlertTriangle,
  Bot,
  Boxes,
  ClipboardList,
  LayoutDashboard,
  LogOut,
  Settings,
  Store,
  TrendingUp,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";

interface AuthUser {
  id: string;
  email: string;
  full_name: string | null;
  role: string;
  store_id: string;
  store_name: string | null;
}

const NAV_ITEMS = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/inventory", label: "Inventory", icon: Boxes },
  { href: "/forecast", label: "Forecast", icon: TrendingUp },
  { href: "/assistant", label: "AI Assistant", icon: Bot },
  { href: "/purchase-orders", label: "Purchase Orders", icon: ClipboardList },
  { href: "/alerts", label: "Alerts", icon: AlertTriangle },
  { href: "/settings", label: "Settings", icon: Settings },
];

export function AppShell({
  title,
  subtitle,
  actions,
  children,
}: {
  title: string;
  subtitle?: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const [user, setUser] = useState<AuthUser | null>(null);

  useEffect(() => {
    axios
      .get("/api/auth/me")
      .then((res) => setUser(res.data))
      .catch(() => {
        router.push("/login");
      });
  }, [router]);

  async function handleLogout() {
    await axios.post("/api/auth/logout");
    router.push("/login");
  }

  return (
    <div className="min-h-screen flex bg-zinc-50 text-zinc-900">
      {/* Sidebar */}
      <aside className="w-64 shrink-0 border-r border-zinc-200 bg-white flex flex-col">
        <div className="p-5 border-b border-zinc-200 flex items-center gap-3">
          <div className="size-9 rounded-lg bg-zinc-900 text-white flex items-center justify-center">
            <Store className="size-5" />
          </div>
          <div className="min-w-0">
            <div className="text-sm font-semibold truncate">Kirana AI</div>
            <div className="text-xs text-zinc-500 truncate">
              {user?.store_name || "Ghaziabad Central"}
            </div>
          </div>
        </div>

        <nav className="flex-1 p-3 space-y-1">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active =
              item.href === "/"
                ? pathname === "/"
                : pathname.startsWith(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={cn(
                  "flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition-colors",
                  active
                    ? "bg-zinc-900 text-white"
                    : "text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900"
                )}
              >
                <Icon className="size-4 shrink-0" />
                {item.label}
              </Link>
            );
          })}
        </nav>

        <div className="p-4 border-t border-zinc-200 space-y-3">
          {user && (
            <div className="text-xs">
              <div className="font-medium text-zinc-900 truncate">
                {user.full_name || user.email}
              </div>
              <div className="text-zinc-500 capitalize">{user.role}</div>
            </div>
          )}
          <Button
            variant="outline"
            size="sm"
            className="w-full justify-start"
            onClick={handleLogout}
          >
            <LogOut className="size-4 mr-2" />
            Sign Out
          </Button>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="bg-white border-b border-zinc-200 px-6 py-4 flex items-center justify-between gap-4">
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-zinc-900">
              {title}
            </h1>
            {subtitle && (
              <p className="text-sm text-zinc-500 mt-0.5">{subtitle}</p>
            )}
          </div>
          {actions && <div className="flex items-center gap-2">{actions}</div>}
        </header>
        <main className="flex-1 p-6 max-w-7xl w-full mx-auto">{children}</main>
      </div>
    </div>
  );
}
