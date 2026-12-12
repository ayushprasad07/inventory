"use client";

import React, { useEffect, useState } from "react";
import { FileText, Upload } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api } from "@/lib/api";

interface StoreOverview {
  store: { id: string; name: string; currency: string; timezone: string; as_of: string };
  suppliers: {
    id: string;
    name: string;
    email: string | null;
    contact_number: string | null;
    lead_time_days: number;
    credit_terms_days: number;
  }[];
  users: {
    id: string;
    email: string;
    full_name: string | null;
    role: string;
    is_active: boolean;
  }[];
}

interface DocInfo {
  doc_id: string;
  filename: string | null;
  supplier_id: string | null;
  chunks: number;
}

export default function SettingsPage() {
  const [overview, setOverview] = useState<StoreOverview | null>(null);
  const [docs, setDocs] = useState<DocInfo[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadMsg, setUploadMsg] = useState<string | null>(null);

  async function loadAll() {
    const [ovRes, docRes] = await Promise.all([
      api.get("/api/v1/store/overview"),
      api.get("/api/v1/documents"),
    ]);
    setOverview(ovRes.data);
    setDocs(docRes.data.documents || []);
  }

  useEffect(() => {
    loadAll();
  }, []);

  async function handleUpload(e: React.FormEvent) {
    e.preventDefault();
    if (!file) return;
    setUploading(true);
    setUploadMsg(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await api.post("/api/v1/documents/upload", fd);
      setUploadMsg(
        `Indexed "${res.data.filename}" (${res.data.chunks_added} chunks) into store FAISS index.`
      );
      setFile(null);
      await loadAll();
    } catch {
      setUploadMsg("Failed to upload document.");
    } finally {
      setUploading(false);
    }
  }

  return (
    <AppShell
      title="Settings & Knowledge Base"
      subtitle="Store configuration, suppliers, team users, and RAG supplier documents"
    >
      <div className="space-y-6">
        {overview && (
          <Card>
            <CardHeader>
              <CardTitle>Store Configuration</CardTitle>
            </CardHeader>
            <CardContent className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-sm">
              <div>
                <div className="text-zinc-500 text-xs">Store Name</div>
                <div className="font-medium">{overview.store.name}</div>
              </div>
              <div>
                <div className="text-zinc-500 text-xs">Currency</div>
                <div className="font-medium">{overview.store.currency}</div>
              </div>
              <div>
                <div className="text-zinc-500 text-xs">Timezone</div>
                <div className="font-medium">{overview.store.timezone}</div>
              </div>
              <div>
                <div className="text-zinc-500 text-xs">Operational Date</div>
                <div className="font-medium font-mono">{overview.store.as_of}</div>
              </div>
            </CardContent>
          </Card>
        )}

        {/* RAG Document Upload */}
        <Card>
          <CardHeader>
            <CardTitle>Supplier Documents (Store-Isolated RAG)</CardTitle>
            <CardDescription>
              Upload PDF, DOCX, or TXT contracts/catalogs indexed into this store&apos;s private FAISS store
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <form onSubmit={handleUpload} className="flex flex-wrap items-center gap-3">
              <input
                type="file"
                accept=".pdf,.docx,.txt"
                onChange={(e) => setFile(e.target.files?.[0] || null)}
                className="text-sm"
              />
              <Button type="submit" size="sm" disabled={!file || uploading}>
                <Upload className="size-4 mr-1.5" />
                {uploading ? "Indexing..." : "Upload Document"}
              </Button>
            </form>
            {uploadMsg && <div className="text-xs text-emerald-700">{uploadMsg}</div>}

            {docs.length > 0 && (
              <div className="divide-y divide-zinc-100 border rounded-lg">
                {docs.map((d) => (
                  <div key={d.doc_id} className="px-4 py-2.5 flex items-center justify-between text-sm">
                    <div className="flex items-center gap-2">
                      <FileText className="size-4 text-zinc-400" />
                      <span>{d.filename || d.doc_id}</span>
                    </div>
                    <Badge variant="secondary">{d.chunks} chunks</Badge>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Suppliers */}
        {overview && (
          <Card>
            <CardHeader>
              <CardTitle>Suppliers ({overview.suppliers.length})</CardTitle>
            </CardHeader>
            <CardContent className="p-0 overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="bg-zinc-50 border-b border-zinc-200 text-xs uppercase text-zinc-600">
                  <tr>
                    <th className="text-left px-4 py-3">Name</th>
                    <th className="text-left px-4 py-3">Email</th>
                    <th className="text-right px-4 py-3">Lead Time</th>
                    <th className="text-right px-4 py-3">Credit Terms</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100">
                  {overview.suppliers.map((s) => (
                    <tr key={s.id}>
                      <td className="px-4 py-3 font-medium">{s.name}</td>
                      <td className="px-4 py-3 text-zinc-600">{s.email}</td>
                      <td className="px-4 py-3 text-right">{s.lead_time_days} days</td>
                      <td className="px-4 py-3 text-right">{s.credit_terms_days} days</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </CardContent>
          </Card>
        )}

        {/* Users */}
        {overview && (
          <Card>
            <CardHeader>
              <CardTitle>Store Users</CardTitle>
            </CardHeader>
            <CardContent className="divide-y divide-zinc-100">
              {overview.users.map((u) => (
                <div key={u.id} className="py-2.5 flex items-center justify-between text-sm">
                  <div>
                    <div className="font-medium">{u.full_name || u.email}</div>
                    <div className="text-xs text-zinc-500">{u.email}</div>
                  </div>
                  <Badge variant="secondary">{u.role}</Badge>
                </div>
              ))}
            </CardContent>
          </Card>
        )}
      </div>
    </AppShell>
  );
}
