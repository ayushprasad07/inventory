"use client";

import React, { useState } from "react";
import Link from "next/link";
import { CheckCircle2, FilePlus2, Loader2 } from "lucide-react";
import { api, formatINR } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";

export interface RecommendationData {
  sku: string;
  product_name?: string | null;
  category?: string | null;
  supplier_name?: string | null;
  lead_time_days?: number | null;
  unit_cost?: number | null;
  forecast_demand: number;
  current_stock: number;
  on_order: number;
  reserved: number;
  safety_stock: number;
  reorder_point: number;
  reorder_qty: number;
  priority: string;
  reason: string;
  event?: string | null;
  order_by?: string | null;
}

export function RecommendationCard({ rec }: { rec: RecommendationData }) {
  const [drafting, setDrafting] = useState(false);
  const [createdPoId, setCreatedPoId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function handleDraftPo() {
    if (rec.reorder_qty <= 0) return;
    setDrafting(true);
    setError(null);
    try {
      const res = await api.post("/api/v1/purchase-orders", {
        items: [{ sku: rec.sku, qty: rec.reorder_qty }],
      });
      setCreatedPoId(res.data.purchase_order.id);
    } catch {
      setError("Failed to draft PO");
    } finally {
      setDrafting(false);
    }
  }

  const badgeVariant =
    rec.priority === "high"
      ? "danger"
      : rec.priority === "medium"
        ? "warning"
        : "secondary";

  const estCost = rec.unit_cost ? rec.unit_cost * rec.reorder_qty : null;

  return (
    <Card className="border-zinc-200 bg-zinc-50/70">
      <CardContent className="p-4 space-y-3">
        <div className="flex items-start justify-between gap-2">
          <div>
            <div className="flex items-center gap-2">
              <span className="font-semibold text-sm text-zinc-900">
                {rec.product_name || rec.sku}
              </span>
              <span className="text-xs font-mono text-zinc-500">{rec.sku}</span>
              <Badge variant={badgeVariant}>{rec.priority}</Badge>
              {rec.event && <Badge variant="info">{rec.event}</Badge>}
            </div>
            <p className="text-xs text-zinc-600 mt-1">{rec.reason}</p>
          </div>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 text-xs bg-white p-2.5 rounded-lg border border-zinc-200">
          <div>
            <div className="text-zinc-500">Reorder Qty</div>
            <div className="font-semibold text-zinc-900">{rec.reorder_qty} units</div>
          </div>
          <div>
            <div className="text-zinc-500">Forecast</div>
            <div className="font-semibold text-zinc-900">{rec.forecast_demand}</div>
          </div>
          <div>
            <div className="text-zinc-500">Current Stock</div>
            <div className="font-semibold text-zinc-900">{rec.current_stock}</div>
          </div>
          <div>
            <div className="text-zinc-500">Safety Stock</div>
            <div className="font-semibold text-zinc-900">{rec.safety_stock}</div>
          </div>
          <div>
            <div className="text-zinc-500">Order By</div>
            <div className="font-semibold text-zinc-900">{rec.order_by || "Immediate"}</div>
          </div>
        </div>

        <div className="flex items-center justify-between gap-3 pt-1">
          <div className="text-xs text-zinc-500">
            Supplier: <span className="font-medium text-zinc-700">{rec.supplier_name || "N/A"}</span>
            {estCost !== null && rec.reorder_qty > 0 && (
              <> · Est. {formatINR(estCost)}</>
            )}
          </div>

          {createdPoId ? (
            <Link
              href={`/purchase-orders/${createdPoId}`}
              className="inline-flex items-center gap-1.5 text-xs font-medium text-emerald-700 hover:underline"
            >
              <CheckCircle2 className="size-4" />
              View Draft PO
            </Link>
          ) : (
            rec.reorder_qty > 0 && (
              <Button size="sm" onClick={handleDraftPo} disabled={drafting}>
                {drafting ? (
                  <Loader2 className="size-3.5 mr-1.5 animate-spin" />
                ) : (
                  <FilePlus2 className="size-3.5 mr-1.5" />
                )}
                Draft PO
              </Button>
            )
          )}
        </div>
        {error && <p className="text-xs text-rose-600">{error}</p>}
      </CardContent>
    </Card>
  );
}
