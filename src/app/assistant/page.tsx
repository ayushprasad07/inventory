"use client";

import React, { useState } from "react";
import Link from "next/link";
import { Bot, CheckCircle2, Loader2, Send, Sparkles, User as UserIcon } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { RecommendationCard, type RecommendationData } from "@/components/recommendation-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api, formatINR } from "@/lib/api";

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  intent?: string;
  traceId?: string;
  recommendations?: RecommendationData[];
  purchaseOrder?: {
    po_id: string;
    status: string;
    supplier_name: string;
    total_amount: number;
    items: { sku: string; product_name: string; qty: number; unit_price: number; line_total: number }[];
  } | null;
}

const SAMPLE_PROMPTS = [
  "Diwali is three weeks away. What should I reorder?",
  "What are my low-stock items right now?",
  "Show forecast demand for Kaju 500g",
  "Draft a purchase order for P001",
  "What is Sharma Traders' lead time?",
];

export default function AssistantPage() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function sendMessage(text: string) {
    const trimmed = text.trim();
    if (!trimmed || loading) return;

    const userMsg: ChatMessage = {
      id: `u-${Date.now()}`,
      role: "user",
      content: trimmed,
    };
    setMessages((prev) => [...prev, userMsg]);
    setInput("");
    setLoading(true);

    try {
      const res = await api.post("/api/v1/assistant/chat", {
        message: trimmed,
        conversation_id: conversationId,
      });
      setConversationId(res.data.conversation_id);
      const assistantMsg: ChatMessage = {
        id: `a-${Date.now()}`,
        role: "assistant",
        content: res.data.response,
        intent: res.data.intent,
        traceId: res.data.trace_id,
        recommendations: res.data.recommendations || [],
        purchaseOrder: res.data.purchase_order || null,
      };
      setMessages((prev) => [...prev, assistantMsg]);
    } catch {
      setMessages((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          role: "assistant",
          content: "Sorry, I could not reach the assistant service. Please try again.",
        },
      ]);
    } finally {
      setLoading(false);
    }
  }

  return (
    <AppShell
      title="AI Inventory Assistant"
      subtitle="Grounded in live stock, Prophet/LightGBM forecasts, and deterministic reorder math"
    >
      <div className="flex flex-col gap-4 max-w-4xl mx-auto">
        {/* Quick Prompts */}
        <div className="flex flex-wrap gap-2">
          {SAMPLE_PROMPTS.map((p) => (
            <Button
              key={p}
              variant="outline"
              size="sm"
              onClick={() => sendMessage(p)}
              disabled={loading}
            >
              <Sparkles className="size-3.5 mr-1.5 text-amber-500" />
              {p}
            </Button>
          ))}
        </div>

        {/* Messages */}
        <Card className="min-h-[420px] flex flex-col">
          <CardContent className="p-5 flex-1 space-y-5">
            {messages.length === 0 ? (
              <div className="h-80 flex flex-col items-center justify-center text-center text-zinc-500 gap-2">
                <Bot className="size-10 text-zinc-300" />
                <div className="font-medium text-zinc-700">Ask about stock, festivals, forecasts, or POs</div>
                <p className="text-xs max-w-md">
                  Every number in my answers comes directly from Python reorder calculations and stored ML forecasts.
                </p>
              </div>
            ) : (
              messages.map((m) => (
                <div key={m.id} className="space-y-3">
                  <div
                    className={`flex gap-3 ${
                      m.role === "user" ? "justify-end" : "justify-start"
                    }`}
                  >
                    {m.role === "assistant" && (
                      <div className="size-8 rounded-lg bg-zinc-900 text-white flex items-center justify-center shrink-0">
                        <Bot className="size-4" />
                      </div>
                    )}
                    <div
                      className={`rounded-xl px-4 py-3 text-sm max-w-[85%] whitespace-pre-wrap ${
                        m.role === "user"
                          ? "bg-zinc-900 text-white"
                          : "bg-white border border-zinc-200 text-zinc-900"
                      }`}
                    >
                      {m.intent && (
                        <div className="mb-1.5 flex items-center gap-2">
                          <Badge variant="secondary">{m.intent}</Badge>
                        </div>
                      )}
                      {m.content}
                    </div>
                    {m.role === "user" && (
                      <div className="size-8 rounded-lg bg-zinc-200 text-zinc-700 flex items-center justify-center shrink-0">
                        <UserIcon className="size-4" />
                      </div>
                    )}
                  </div>

                  {/* Embedded RecommendationCards */}
                  {m.recommendations && m.recommendations.length > 0 && (
                    <div className="pl-11 space-y-2.5">
                      {m.recommendations
                        .filter((r) => r.reorder_qty > 0)
                        .slice(0, 4)
                        .map((rec) => (
                          <RecommendationCard key={`${m.id}-${rec.sku}`} rec={rec} />
                        ))}
                    </div>
                  )}

                  {/* Embedded Drafted Purchase Order Card */}
                  {m.purchaseOrder && (
                    <div className="pl-11">
                      <Card className="border-emerald-200 bg-emerald-50/50">
                        <CardContent className="p-4 flex items-center justify-between gap-4">
                          <div>
                            <div className="flex items-center gap-2 text-sm font-semibold text-zinc-900">
                              <CheckCircle2 className="size-4 text-emerald-600" />
                              Draft PO Created — {m.purchaseOrder.supplier_name}
                              <Badge variant="warning">{m.purchaseOrder.status}</Badge>
                            </div>
                            <div className="text-xs text-zinc-600 mt-1">
                              Total: {formatINR(m.purchaseOrder.total_amount)} ·{" "}
                              {m.purchaseOrder.items.length} line item(s)
                            </div>
                          </div>
                          <Link href={`/purchase-orders/${m.purchaseOrder.po_id}`}>
                            <Button size="sm">Review & Approve</Button>
                          </Link>
                        </CardContent>
                      </Card>
                    </div>
                  )}
                </div>
              ))
            )}

            {loading && (
              <div className="flex items-center gap-2 text-sm text-zinc-500 pl-11">
                <Loader2 className="size-4 animate-spin" />
                Running forecast & reorder tools...
              </div>
            )}
          </CardContent>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              sendMessage(input);
            }}
            className="border-t border-zinc-200 p-4 flex gap-2 bg-white rounded-b-xl"
          >
            <Input
              placeholder="Ask e.g. Diwali is three weeks away. What should I reorder?"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={loading}
            />
            <Button type="submit" disabled={loading || !input.trim()}>
              <Send className="size-4 mr-1.5" />
              Send
            </Button>
          </form>
        </Card>
      </div>
    </AppShell>
  );
}
