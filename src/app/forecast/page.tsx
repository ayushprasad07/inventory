"use client";

import React, { useEffect, useState } from "react";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceArea,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AppShell } from "@/components/app-shell";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api } from "@/lib/api";

interface ForecastDay {
  ds: string;
  yhat: number;
  yhat_lower: number;
  yhat_upper: number;
  actual: number | null;
}

interface ForecastResponse {
  sku: string;
  product: string;
  category: string;
  forecast_days: number;
  predicted_demand: number;
  model: string;
  metrics: {
    mae?: number;
    rmse?: number;
    wape?: number;
    mape?: number;
    diwali_wape?: number;
  } | null;
  daily: ForecastDay[];
}

interface SkuOption {
  sku: string;
  name: string;
  category: string;
  prophet_wape: number | null;
  lightgbm_wape: number | null;
  winner: string;
}

export default function ForecastPage() {
  const [skuList, setSkuList] = useState<SkuOption[]>([]);
  const [selectedSku, setSelectedSku] = useState("P001");
  const [model, setModel] = useState<"prophet" | "lightgbm">("prophet");
  const [days, setDays] = useState(91);
  const [startDate, setStartDate] = useState("2026-09-01");
  const [data, setData] = useState<ForecastResponse | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api.get("/api/v1/forecast/overview/summary?days=7").then((res) => {
      setSkuList(res.data.model_comparison || []);
    });
  }, []);

  useEffect(() => {
    setLoading(true);
    api
      .get(`/api/v1/forecast/${selectedSku}?days=${days}&model=${model}&start_date=${startDate}`)
      .then((res) => setData(res.data))
      .finally(() => setLoading(false));
  }, [selectedSku, model, days, startDate]);

  const hasDiwaliWindow = data?.daily.some(
    (d) => d.ds >= "2026-11-01" && d.ds <= "2026-11-11"
  );

  return (
    <AppShell
      title="Demand Forecasts"
      subtitle="Actual vs predicted demand with confidence intervals and Diwali-2026 window"
    >
      <div className="space-y-6">
        {/* Controls */}
        <Card>
          <CardContent className="p-4 flex flex-wrap items-center gap-4">
            <div className="space-y-1">
              <div className="text-xs font-medium text-zinc-500">Product SKU</div>
              <select
                className="h-9 rounded-lg border border-input bg-background px-3 text-sm min-w-[240px]"
                value={selectedSku}
                onChange={(e) => setSelectedSku(e.target.value)}
              >
                {skuList.length > 0 ? (
                  skuList.map((s) => (
                    <option key={s.sku} value={s.sku}>
                      {s.sku} — {s.name} ({s.category})
                    </option>
                  ))
                ) : (
                  <option value="P001">P001 — Kaju 500g</option>
                )}
              </select>
            </div>

            <div className="space-y-1">
              <div className="text-xs font-medium text-zinc-500">Model</div>
              <select
                className="h-9 rounded-lg border border-input bg-background px-3 text-sm"
                value={model}
                onChange={(e) => setModel(e.target.value as "prophet" | "lightgbm")}
              >
                <option value="prophet">Prophet (Holidays + Regressors)</option>
                <option value="lightgbm">LightGBM (Lags + Calendar)</option>
              </select>
            </div>

            <div className="space-y-1">
              <div className="text-xs font-medium text-zinc-500">Window</div>
              <select
                className="h-9 rounded-lg border border-input bg-background px-3 text-sm"
                value={`${startDate}:${days}`}
                onChange={(e) => {
                  const [sd, d] = e.target.value.split(":");
                  setStartDate(sd);
                  setDays(Number(d));
                }}
              >
                <option value="2026-09-01:91">Test Split + Diwali (Sep–Nov 2026)</option>
                <option value="2026-10-18:28">Next 28 Days (From Oct 18)</option>
                <option value="2026-10-18:21">Next 21 Days (From Oct 18)</option>
                <option value="2026-09-01:119">Full Horizon (Sep–Dec 2026)</option>
              </select>
            </div>

            {data?.metrics && (
              <div className="ml-auto flex flex-wrap items-center gap-2">
                <Badge variant="info">
                  WAPE: {((data.metrics.wape ?? 0) * 100).toFixed(1)}%
                </Badge>
                <Badge variant="warning">
                  Diwali WAPE: {((data.metrics.diwali_wape ?? 0) * 100).toFixed(1)}%
                </Badge>
                <Badge variant="secondary">
                  Total Predicted: {data.predicted_demand.toFixed(0)} units
                </Badge>
              </div>
            )}
          </CardContent>
        </Card>

        {/* Chart */}
        <Card>
          <CardHeader>
            <CardTitle>
              {data ? `${data.product} (${data.sku}) — ${data.model.toUpperCase()}` : "Loading..."}
            </CardTitle>
            <CardDescription>
              Shaded amber region highlights the Diwali 2026 festive window (Nov 1 – Nov 11)
            </CardDescription>
          </CardHeader>
          <CardContent>
            {loading || !data ? (
              <div className="h-80 flex items-center justify-center text-sm text-zinc-500">
                Loading forecast series...
              </div>
            ) : (
              <div className="h-80 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={data.daily}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e4e4e7" />
                    <XAxis dataKey="ds" tick={{ fontSize: 11 }} />
                    <YAxis tick={{ fontSize: 11 }} />
                    <Tooltip />
                    {hasDiwaliWindow && (
                      <ReferenceArea
                        x1="2026-11-01"
                        x2="2026-11-11"
                        fill="#fef3c7"
                        fillOpacity={0.6}
                      />
                    )}
                    <Area
                      type="monotone"
                      dataKey="yhat_upper"
                      stroke="none"
                      fill="#bae6fd"
                      fillOpacity={0.35}
                      name="Upper 90%"
                    />
                    <Line
                      type="monotone"
                      dataKey="yhat"
                      stroke="#0284c7"
                      strokeWidth={2}
                      dot={false}
                      name="Predicted (yhat)"
                    />
                    <Line
                      type="monotone"
                      dataKey="actual"
                      stroke="#18181b"
                      strokeWidth={2}
                      dot={false}
                      name="Actual Sold"
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </AppShell>
  );
}
