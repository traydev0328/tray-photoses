"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, auth } from "@/lib/api";
import { won } from "@/lib/format";

type Fav = { id: number; query: string; category: string };
type Hist = { id: number; query: string; at: string };
type Alert = { id: number; query: string; target_price: number };

export default function Me() {
  const [ready, setReady] = useState(false);
  const [favs, setFavs] = useState<Fav[]>([]);
  const [hist, setHist] = useState<Hist[]>([]);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [err, setErr] = useState("");

  async function reload() {
    try {
      const [f, h, a] = await Promise.all([api<Fav[]>("/me/favorites"), api<Hist[]>("/me/history"), api<Alert[]>("/me/alerts")]);
      setFavs(f); setHist(h); setAlerts(a);
    } catch (e) { setErr((e as Error).message); }
  }
  useEffect(() => { if (auth.get()) reload(); setReady(true); }, []);
  if (!ready) return null;
  if (!auth.get()) return <p className="card text-sm">로그인 후 이용할 수 있어요. 상단의 로그인 버튼을 눌러주세요.</p>;
  const del = async (path: string) => { await api(path, { method: "DELETE" }); reload(); };

  return (
    <div className="space-y-6">
      {err && <p className="text-sm text-red-600" role="alert">{err}</p>}
      <section className="card"><h2 className="mb-2 font-semibold">즐겨찾기</h2>
        {favs.length === 0 ? <p className="text-sm text-gray-400">아직 없어요</p> : <ul className="divide-y divide-gray-100 text-sm">{favs.map((f) => (
          <li key={f.id} className="flex items-center justify-between py-2"><Link className="hover:text-brand" href={`/report?q=${encodeURIComponent(f.query)}&c=${f.category}`}>{f.query}</Link><button className="text-xs text-gray-400 hover:text-red-600" onClick={() => del(`/me/favorites/${f.id}`)}>삭제</button></li>))}</ul>}
      </section>
      <section className="card"><h2 className="mb-1 font-semibold">가격 하락 알림 설정</h2><p className="mb-2 text-[11px] text-gray-500">웹에서는 설정만 저장되고, 이메일·푸시 발송은 앱 출시 시점에 시작돼요.</p>
        {alerts.length === 0 ? <p className="text-sm text-gray-400">아직 없어요</p> : <ul className="divide-y divide-gray-100 text-sm">{alerts.map((a) => (
          <li key={a.id} className="flex items-center justify-between py-2"><span>{a.query} · 목표 {won(a.target_price)}</span><button className="text-xs text-gray-400 hover:text-red-600" onClick={() => del(`/me/alerts/${a.id}`)}>삭제</button></li>))}</ul>}
      </section>
      <section className="card"><div className="mb-2 flex justify-between"><h2 className="font-semibold">검색 기록</h2>{hist.length > 0 && <button className="text-xs text-gray-400 hover:text-red-600" onClick={() => del("/me/history")}>전체 삭제</button>}</div>
        {hist.length === 0 ? <p className="text-sm text-gray-400">아직 없어요</p> : <ul className="divide-y divide-gray-100 text-sm">{hist.map((h) => (
          <li key={h.id} className="flex justify-between py-2"><Link className="hover:text-brand" href={`/report?q=${encodeURIComponent(h.query)}`}>{h.query}</Link><span className="text-xs text-gray-400">{new Date(h.at).toLocaleDateString("ko-KR")}</span></li>))}</ul>}
      </section>
    </div>
  );
}
