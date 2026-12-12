"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { Check, ExternalLink, X } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { api, formatINR } from "@/lib/api";

interface PurchaseOrderSummary {
  id: string;
  supplier_name: string;
  status: string;
  total_amount: number;
  created_at: string;
  items: { sku: string; product_name: string; quantity: number }[];
}

export default function PurchaseOrdersPage() {
  const [orders, setOrders] = useState<PurchaseOrderSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<string | null>(null);

  async function loadOrders() {
    setLoading(true);
    try {
      const res = await api.get("/api/v1/purchase-orders");
      setOrders(res.data.purchase_orders || []);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadOrders();
  }, []);

  async function handleDecision(id: string, action: "approve" | "reject") {
    setNotice(null);
    try {
      await api.post(`/api/v1/purchase-orders/${id}/${action}`, {});
      await loadOrders();
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        `Failed to ${action}`;
      setNotice(msg);
      await loadOrders();
    }
  }

  return (
    <AppShell
      title="Purchase Orders"
      subtitle="Human-in-the-loop approval required before finalizing supplier orders"
    >
      <div className="space-y-4">
        {notice && (
          <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-2.5 text-sm text-amber-800">
            {notice}
          </div>
        )}

        <Card>
          <CardContent className="p-0 overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-zinc-50 border-b border-zinc-200 text-xs uppercase text-zinc-600">
                <tr>
                  <th className="text-left px-4 py-3">PO ID</th>
                  <th className="text-left px-4 py-3">Supplier</th>
                  <th className="text-right px-4 py-3">Items</th>
                  <th className="text-right px-4 py-3">Total Amount</th>
                  <th className="text-left px-4 py-3">Status</th>
                  <th className="text-left px-4 py-3">Created</th>
                  <th className="text-right px-4 py-3">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100">
                {loading ? (
                  <tr>
                    <td colSpan={7} className="px-4 py-6 text-center text-zinc-500">
                      Loading purchase orders...
                    </td>
                  </tr>
                ) : orders.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="px-4 py-8 text-center text-zinc-500">
                      No purchase orders yet. Ask the{" "}
                      <Link href="/assistant" className="text-sky-700 hover:underline">
                        AI Assistant
                      </Link>{" "}
                      to draft one.
                    </td>
                  </tr>
                ) : (
                  orders.map((po) => (
                    <tr key={po.id} className="hover:bg-zinc-50">
                      <td className="px-4 py-3 font-mono text-xs">
                        <Link
                          href={`/purchase-orders/${po.id}`}
                          className="text-sky-700 hover:underline"
                        >
                          {po.id.slice(0, 8)}...
                        </Link>
                      </td>
                      <td className="px-4 py-3 font-medium">{po.supplier_name}</td>
                      <td className="px-4 py-3 text-right">{po.items.length}</td>
                      <td className="px-4 py-3 text-right font-semibold">
                        {formatINR(po.total_amount)}
                      </td>
                      <td className="px-4 py-3">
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
                      </td>
                      <td className="px-4 py-3 text-xs text-zinc-500">
                        {new Date(po.created_at).toLocaleString()}
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          {po.status === "pending_approval" && (
                            <>
                              <Button
                                size="xs"
                                onClick={() => handleDecision(po.id, "approve")}
                              >
                                <Check className="size-3.5 mr-1" />
                                Approve
                              </Button>
                              <Button
                                size="xs"
                                variant="destructive"
                                onClick={() => handleDecision(po.id, "reject")}
                              >
                                <X className="size-3.5 mr-1" />
                                Reject
                              </Button>
                            </>
                          )}
                          <Link href={`/purchase-orders/${po.id}`}>
                            <Button size="xs" variant="outline">
                              <ExternalLink className="size-3.5" />
                            </Button>
                          </Link>
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </CardContent>
        </Card>
      </div>
    </AppShell>
  );
}
