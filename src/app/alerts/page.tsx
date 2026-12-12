"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { AlertTriangle, PackagePlus, TrendingUp } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { api } from "@/lib/api";

interface AlertItem {
  id: string;
  type: "low_stock" | "demand_spike" | "overstock";
  severity: "high" | "medium" | "low";
  sku: string;
  product_name: string;
  message: string;
}

export default function AlertsPage() {
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [filter, setFilter] = useState<string>("all");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api
      .get("/api/v1/alerts")
      .then((res) => setAlerts(res.data.alerts || []))
      .finally(() => setLoading(false));
  }, []);

  const visible = filter === "all" ? alerts : alerts.filter((a) => a.type === filter);

  return (
    <AppShell
      title="Inventory Alerts"
      subtitle="Real-time low stock, festive demand spikes, and overstock warnings"
    >
      <div className="space-y-4">
        <div className="flex flex-wrap gap-2">
          {[
            { key: "all", label: `All (${alerts.length})` },
            { key: "low_stock", label: "Low Stock" },
            { key: "demand_spike", label: "Demand Spikes" },
            { key: "overstock", label: "Overstock" },
          ].map((tab) => (
            <Button
              key={tab.key}
              size="sm"
              variant={filter === tab.key ? "default" : "outline"}
              onClick={() => setFilter(tab.key)}
            >
              {tab.label}
            </Button>
          ))}
        </div>

        <div className="space-y-3">
          {loading ? (
            <div className="text-sm text-zinc-500">Loading alerts...</div>
          ) : visible.length === 0 ? (
            <Card>
              <CardContent className="p-6 text-sm text-zinc-500">No alerts in this category.</CardContent>
            </Card>
          ) : (
            visible.map((a) => (
              <Card key={a.id}>
                <CardContent className="p-4 flex items-center justify-between gap-4">
                  <div className="flex items-start gap-3">
                    <div className="mt-0.5">
                      {a.type === "demand_spike" ? (
                        <TrendingUp className="size-5 text-sky-600" />
                      ) : a.type === "overstock" ? (
                        <PackagePlus className="size-5 text-zinc-500" />
                      ) : (
                        <AlertTriangle className="size-5 text-amber-600" />
                      )}
                    </div>
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-medium text-sm">{a.product_name}</span>
                        <span className="font-mono text-xs text-zinc-500">{a.sku}</span>
                        <Badge
                          variant={
                            a.severity === "high"
                              ? "danger"
                              : a.severity === "medium"
                                ? "warning"
                                : "secondary"
                          }
                        >
                          {a.type.replace("_", " ")}
                        </Badge>
                      </div>
                      <p className="text-sm text-zinc-600 mt-1">{a.message}</p>
                    </div>
                  </div>
                  <Link href="/assistant">
                    <Button size="sm" variant="outline">
                      Ask AI
                    </Button>
                  </Link>
                </CardContent>
              </Card>
            ))
          )}
        </div>
      </div>
    </AppShell>
  );
}
