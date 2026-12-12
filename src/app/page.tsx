"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AlertTriangle, Bot, Boxes, ClipboardList, IndianRupee } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api, formatINR } from "@/lib/api";

interface OverviewData {
  store: { id: string; name: string; currency: string; timezone: string; as_of: string };
  total_products: number;
  low_stock_count: number;
  inventory_value: number;
  pending_pos_count: number;
  attention_list: {
    sku: string;
    name: string;
    category: string;
    current_stock: number;
    reorder_point: number;
    safety_stock: number;
    supplier: string | null;
  }[];
}

interface DailyForecastPoint {
  ds: string;
  predicted: number;
  lower: number;
  upper: number;
  actual: number | null;
}

export default function OverviewPage() {
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [forecast7d, setForecast7d] = useState<DailyForecastPoint[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([
      api.get("/api/v1/store/overview"),
      api.get("/api/v1/forecast/overview/summary?days=7&model=prophet"),
    ])
      .then(([ovRes, fcRes]) => {
        setOverview(ovRes.data);
        setForecast7d(fcRes.data.daily_total || []);
      })
      .finally(() => setLoading(false));
  }, []);

  return (
    <AppShell
      title="Store Overview"
      subtitle={
        overview
          ? `${overview.store.name} · Operational date ${overview.store.as_of}`
          : "Loading store summary..."
      }
      actions={
        <Link href="/assistant">
          <Button>
            <Bot className="size-4 mr-2" />
            Ask Assistant
          </Button>
        </Link>
      }
    >
      {loading || !overview ? (
        <div className="text-sm text-zinc-500">Loading dashboard...</div>
      ) : (
        <div className="space-y-6">
          {/* KPI Cards */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <Card>
              <CardHeader className="pb-2">
                <CardDescription className="flex items-center justify-between">
                  <span>Total Products</span>
                  <Boxes className="size-4 text-zinc-400" />
                </CardDescription>
                <CardTitle className="text-2xl">{overview.total_products}</CardTitle>
              </CardHeader>
              <CardContent className="text-xs text-zinc-500">Active SKUs tracked daily</CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-2">
                <CardDescription className="flex items-center justify-between">
                  <span>Low-Stock SKUs</span>
                  <AlertTriangle className="size-4 text-amber-500" />
                </CardDescription>
                <CardTitle className="text-2xl text-amber-700">
                  {overview.low_stock_count}
                </CardTitle>
              </CardHeader>
              <CardContent className="text-xs text-zinc-500">
                At or below reorder point (ROP)
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-2">
                <CardDescription className="flex items-center justify-between">
                  <span>Inventory Value</span>
                  <IndianRupee className="size-4 text-emerald-600" />
                </CardDescription>
                <CardTitle className="text-2xl">{formatINR(overview.inventory_value)}</CardTitle>
              </CardHeader>
              <CardContent className="text-xs text-zinc-500">Valued at supplier cost price</CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-2">
                <CardDescription className="flex items-center justify-between">
                  <span>Pending POs</span>
                  <ClipboardList className="size-4 text-sky-600" />
                </CardDescription>
                <CardTitle className="text-2xl">{overview.pending_pos_count}</CardTitle>
              </CardHeader>
              <CardContent className="text-xs text-zinc-500">
                <Link href="/purchase-orders" className="text-sky-700 hover:underline">
                  Review & approve orders →
                </Link>
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            {/* 7-Day Forecast Chart */}
            <Card className="lg:col-span-2">
              <CardHeader>
                <CardTitle>7-Day Store Demand Forecast (All 60 SKUs)</CardTitle>
                <CardDescription>
                  Prophet aggregated daily units forecast with confidence interval
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className="h-72 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={forecast7d}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e4e4e7" />
                      <XAxis dataKey="ds" tick={{ fontSize: 12 }} />
                      <YAxis tick={{ fontSize: 12 }} />
                      <Tooltip />
                      <Area
                        type="monotone"
                        dataKey="upper"
                        stroke="none"
                        fill="#e0f2fe"
                        name="Upper Bound"
                      />
                      <Area
                        type="monotone"
                        dataKey="predicted"
                        stroke="#0284c7"
                        strokeWidth={2}
                        fill="#bae6fd"
                        fillOpacity={0.35}
                        name="Predicted Units"
                      />
                      <Area
                        type="monotone"
                        dataKey="actual"
                        stroke="#18181b"
                        strokeWidth={2}
                        fill="none"
                        name="Actual Sold"
                      />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              </CardContent>
            </Card>

            {/* Attention List */}
            <Card>
              <CardHeader>
                <CardTitle>Needs Attention</CardTitle>
                <CardDescription>Items at or below reorder point</CardDescription>
              </CardHeader>
              <CardContent>
                {overview.attention_list.length === 0 ? (
                  <p className="text-sm text-zinc-500">All SKUs are above ROP.</p>
                ) : (
                  <div className="space-y-3">
                    {overview.attention_list.slice(0, 7).map((item) => (
                      <div
                        key={item.sku}
                        className="flex items-center justify-between gap-2 border-b border-zinc-100 pb-2 last:border-none"
                      >
                        <div className="min-w-0">
                          <div className="text-sm font-medium truncate">{item.name}</div>
                          <div className="text-xs text-zinc-500">
                            {item.sku} · {item.supplier || "Supplier"}
                          </div>
                        </div>
                        <div className="text-right shrink-0">
                          <Badge
                            variant={
                              item.current_stock <= item.safety_stock ? "danger" : "warning"
                            }
                          >
                            {item.current_stock} / ROP {item.reorder_point}
                          </Badge>
                        </div>
                      </div>
                    ))}
                    <Link
                      href="/inventory"
                      className="block text-xs font-medium text-sky-700 hover:underline pt-1"
                    >
                      View full inventory table →
                    </Link>
                  </div>
                )}
              </CardContent>
            </Card>
          </div>
        </div>
      )}
    </AppShell>
  );
}
