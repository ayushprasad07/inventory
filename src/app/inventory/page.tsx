"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Search, X } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api, formatINR } from "@/lib/api";

interface InventoryItem {
  sku: string;
  name: string;
  category: string;
  current_stock: number;
  reserved_stock: number;
  on_order: number;
  inventory_position: number;
  safety_stock: number;
  reorder_point: number;
  cost_price: number;
  selling_price: number;
  supplier_name: string | null;
  lead_time_days: number;
  status: "critical" | "low" | "healthy";
}

interface HistoryPoint {
  date: string;
  units_sold: number;
  stockout: boolean;
  stock_on_hand: number | null;
}

export default function InventoryPage() {
  const [items, setItems] = useState<InventoryItem[]>([]);
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("All");
  const [statusFilter, setStatusFilter] = useState("all");
  const [selectedSku, setSelectedSku] = useState<InventoryItem | null>(null);
  const [history, setHistory] = useState<HistoryPoint[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api
      .get("/api/v1/inventory")
      .then((res) => setItems(res.data.items || []))
      .finally(() => setLoading(false));
  }, []);

  const categories = useMemo(() => {
    const cats = Array.from(new Set(items.map((i) => i.category).filter(Boolean)));
    return ["All", ...cats];
  }, [items]);

  const filtered = useMemo(() => {
    return items.filter((item) => {
      if (category !== "All" && item.category !== category) return false;
      if (statusFilter !== "all" && item.status !== statusFilter) return false;
      if (search.trim()) {
        const q = search.toLowerCase();
        if (!item.sku.toLowerCase().includes(q) && !item.name.toLowerCase().includes(q)) {
          return false;
        }
      }
      return true;
    });
  }, [items, category, statusFilter, search]);

  async function openHistory(item: InventoryItem) {
    setSelectedSku(item);
    setHistory([]);
    const res = await api.get(`/api/v1/inventory/${item.sku}/history?days=45`);
    setHistory(res.data.history || []);
  }

  return (
    <AppShell
      title="Inventory"
      subtitle="Stock levels, safety stock, and reorder points across all 60 SKUs"
    >
      <div className="space-y-4">
        {/* Filters */}
        <Card>
          <CardContent className="p-4 flex flex-wrap items-center gap-3">
            <div className="relative flex-1 min-w-[220px]">
              <Search className="size-4 text-zinc-400 absolute left-3 top-2.5" />
              <Input
                placeholder="Search SKU or product name..."
                className="pl-9"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>

            <select
              className="h-9 rounded-lg border border-input bg-background px-3 text-sm"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
            >
              {categories.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>

            <select
              className="h-9 rounded-lg border border-input bg-background px-3 text-sm"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
            >
              <option value="all">All Statuses</option>
              <option value="critical">Critical</option>
              <option value="low">Low</option>
              <option value="healthy">Healthy</option>
            </select>
          </CardContent>
        </Card>

        {/* Table */}
        <Card>
          <CardContent className="p-0 overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-zinc-50 border-b border-zinc-200 text-zinc-600 text-xs uppercase">
                <tr>
                  <th className="text-left px-4 py-3">SKU</th>
                  <th className="text-left px-4 py-3">Product</th>
                  <th className="text-left px-4 py-3">Category</th>
                  <th className="text-right px-4 py-3">Stock</th>
                  <th className="text-right px-4 py-3">On Order</th>
                  <th className="text-right px-4 py-3">ROP</th>
                  <th className="text-right px-4 py-3">Safety</th>
                  <th className="text-right px-4 py-3">Price</th>
                  <th className="text-left px-4 py-3">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100">
                {loading ? (
                  <tr>
                    <td colSpan={9} className="px-4 py-6 text-center text-zinc-500">
                      Loading inventory...
                    </td>
                  </tr>
                ) : (
                  filtered.map((item) => (
                    <tr
                      key={item.sku}
                      onClick={() => openHistory(item)}
                      className="hover:bg-zinc-50 cursor-pointer transition-colors"
                    >
                      <td className="px-4 py-3 font-mono text-xs text-zinc-500">{item.sku}</td>
                      <td className="px-4 py-3 font-medium text-zinc-900">{item.name}</td>
                      <td className="px-4 py-3 text-zinc-600">{item.category}</td>
                      <td className="px-4 py-3 text-right font-semibold">{item.current_stock}</td>
                      <td className="px-4 py-3 text-right text-zinc-600">{item.on_order}</td>
                      <td className="px-4 py-3 text-right">{item.reorder_point}</td>
                      <td className="px-4 py-3 text-right text-zinc-600">{item.safety_stock}</td>
                      <td className="px-4 py-3 text-right">{formatINR(item.selling_price)}</td>
                      <td className="px-4 py-3">
                        <Badge
                          variant={
                            item.status === "critical"
                              ? "danger"
                              : item.status === "low"
                                ? "warning"
                                : "success"
                          }
                        >
                          {item.status}
                        </Badge>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </CardContent>
        </Card>

        {/* Stock History Drawer / Card */}
        {selectedSku && (
          <Card className="border-zinc-300">
            <CardHeader className="flex flex-row items-center justify-between">
              <div>
                <CardTitle>
                  {selectedSku.name} ({selectedSku.sku}) — Trailing 45-Day History
                </CardTitle>
                <CardDescription>
                  Supplier: {selectedSku.supplier_name} (Lead time {selectedSku.lead_time_days}d)
                </CardDescription>
              </div>
              <Button variant="ghost" size="icon-sm" onClick={() => setSelectedSku(null)}>
                <X className="size-4" />
              </Button>
            </CardHeader>
            <CardContent>
              <div className="h-64 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={history}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e4e4e7" />
                    <XAxis dataKey="date" tick={{ fontSize: 11 }} />
                    <YAxis tick={{ fontSize: 11 }} />
                    <Tooltip />
                    <Line
                      type="monotone"
                      dataKey="stock_on_hand"
                      stroke="#0284c7"
                      strokeWidth={2}
                      dot={false}
                      name="Stock On Hand"
                    />
                    <Line
                      type="monotone"
                      dataKey="units_sold"
                      stroke="#18181b"
                      strokeWidth={2}
                      dot={false}
                      name="Units Sold"
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </CardContent>
          </Card>
        )}
      </div>
    </AppShell>
  );
}
