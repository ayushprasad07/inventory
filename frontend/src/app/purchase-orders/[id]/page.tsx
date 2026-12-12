"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft, CheckCircle2, XCircle } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api, formatINR } from "@/lib/api";

interface PODetail {
  id: string;
  supplier_name: string;
  supplier_email: string | null;
  lead_time_days: number;
  status: string;
  total_amount: number;
  created_at: string;
  approved_at: string | null;
  items: {
    id: string;
    sku: string;
    product_name: string;
    category: string | null;
    quantity: number;
    unit_price: number;
    line_total: number;
  }[];
  approvals: {
    id: string;
    decision: string;
    comment: string | null;
    decided_at: string;
    user_email: string;
    user_name: string | null;
  }[];
}

export default function PurchaseOrderDetailPage() {
  const params = useParams<{ id: string }>();
  const poId = params.id;
  const [po, setPo] = useState<PODetail | null>(null);
  const [comment, setComment] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function fetchPo() {
    const res = await api.get(`/api/v1/purchase-orders/${poId}`);
    setPo(res.data);
  }

  useEffect(() => {
    if (poId) fetchPo();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [poId]);

  async function handleAction(action: "approve" | "reject") {
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.post(`/api/v1/purchase-orders/${poId}/${action}`, {
        comment: comment.trim() || null,
      });
      setPo(res.data);
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        `Unable to ${action} PO`;
      setError(msg);
      await fetchPo();
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AppShell
      title="Purchase Order Detail"
      subtitle={po ? `PO ${po.id} · ${po.supplier_name}` : "Loading purchase order..."}
      actions={
        <Link href="/purchase-orders">
          <Button variant="outline" size="sm">
            <ArrowLeft className="size-4 mr-1.5" />
            All POs
          </Button>
        </Link>
      }
    >
      {!po ? (
        <div className="text-sm text-zinc-500">Loading...</div>
      ) : (
        <div className="space-y-6">
          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
              {error}
            </div>
          )}

          {/* Header Summary */}
          <Card>
            <CardHeader className="flex flex-row items-start justify-between gap-4">
              <div>
                <CardTitle>{po.supplier_name}</CardTitle>
                <CardDescription>
                  {po.supplier_email || "No supplier email"} · Lead time {po.lead_time_days} days
                </CardDescription>
              </div>
              <div className="text-right space-y-1">
                <Badge
                  variant={
                    po.status === "approved"
                      ? "success"
                      : po.status === "rejected"
                        ? "danger"
                        : "warning"
                  }
                >
                  {po.status}
                </Badge>
                <div className="text-lg font-bold">{formatINR(po.total_amount)}</div>
              </div>
            </CardHeader>

            {po.status === "pending_approval" && (
              <CardContent className="border-t border-zinc-100 pt-4 flex flex-wrap items-center gap-3">
                <Input
                  placeholder="Optional approval/rejection note..."
                  value={comment}
                  onChange={(e) => setComment(e.target.value)}
                  className="max-w-sm"
                />
                <Button disabled={submitting} onClick={() => handleAction("approve")}>
                  <CheckCircle2 className="size-4 mr-1.5" />
                  Approve PO
                </Button>
                <Button
                  variant="destructive"
                  disabled={submitting}
                  onClick={() => handleAction("reject")}
                >
                  <XCircle className="size-4 mr-1.5" />
                  Reject PO
                </Button>
              </CardContent>
            )}
          </Card>

          {/* Line Items */}
          <Card>
            <CardHeader>
              <CardTitle>Order Items</CardTitle>
            </CardHeader>
            <CardContent className="p-0 overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="bg-zinc-50 border-b border-zinc-200 text-xs uppercase text-zinc-600">
                  <tr>
                    <th className="text-left px-4 py-3">SKU</th>
                    <th className="text-left px-4 py-3">Product</th>
                    <th className="text-left px-4 py-3">Category</th>
                    <th className="text-right px-4 py-3">Quantity</th>
                    <th className="text-right px-4 py-3">Unit Price</th>
                    <th className="text-right px-4 py-3">Line Total</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100">
                  {po.items.map((item) => (
                    <tr key={item.id}>
                      <td className="px-4 py-3 font-mono text-xs text-zinc-500">{item.sku}</td>
                      <td className="px-4 py-3 font-medium">{item.product_name}</td>
                      <td className="px-4 py-3 text-zinc-600">{item.category}</td>
                      <td className="px-4 py-3 text-right">{item.quantity}</td>
                      <td className="px-4 py-3 text-right">{formatINR(item.unit_price)}</td>
                      <td className="px-4 py-3 text-right font-semibold">
                        {formatINR(item.line_total)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </CardContent>
          </Card>

          {/* Approval Audit Trail */}
          {po.approvals.length > 0 && (
            <Card>
              <CardHeader>
                <CardTitle>Approval History</CardTitle>
              </CardHeader>
              <CardContent className="space-y-2">
                {po.approvals.map((a) => (
                  <div
                    key={a.id}
                    className="flex items-center justify-between text-sm border-b border-zinc-100 pb-2 last:border-none"
                  >
                    <div>
                      <Badge variant={a.decision === "approved" ? "success" : "danger"}>
                        {a.decision}
                      </Badge>{" "}
                      by <span className="font-medium">{a.user_name || a.user_email}</span>
                      {a.comment && <span className="text-zinc-500"> — “{a.comment}”</span>}
                    </div>
                    <span className="text-xs text-zinc-500">
                      {new Date(a.decided_at).toLocaleString()}
                    </span>
                  </div>
                ))}
              </CardContent>
            </Card>
          )}
        </div>
      )}
    </AppShell>
  );
}
