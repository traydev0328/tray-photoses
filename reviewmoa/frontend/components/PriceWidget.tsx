"use client";
import { useState } from "react";
import { api, auth } from "@/lib/api";
import { toPoints, won } from "@/lib/format";
import type { PriceBlock } from "@/lib/types";

function Chart({ data }: { data: { t: string; price: number }[] }) {
  const W = 320, H = 120;
  const { pts, min, max } = toPoints(data.map((d) => d.price), W, H);
  const line = pts.map((p) => p.join(",")).join(" ");
  const last = pts[pts.length - 1];
  return (
    <figure>
      <svg viewBox={`0 0 ${W} ${H}`} className="h-32 w-full" role="img" aria-label={`가격 추이: 최저 ${won(min)}, 최고 ${won(max)}`}>
        <polyline points={`${pts[0][0]},${H - 8} ${line} ${last[0]},${H - 8}`} fill="rgba(37,99,235,.08)" stroke="none" />
        <polyline points={line} fill="none" stroke="#2563eb" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
        {data.length > 1 && <circle cx={last[0]} cy={last[1]} r="3.5" fill="#2563eb" />}
      </svg>
      <figcaption className="flex justify-between text-[11px] text-gray-500"><span>{data[0].t.slice(0, 10)}</span><span>최저 {won(min)} · 최고 {won(max)}</span><span>{data[data.length - 1].t.slice(0, 10)}</span></figcaption>
    </figure>
  );
}

export default function PriceWidget({ price, query }: { price: PriceBlock; query: string }) {
  const [target, setTarget] = useState("");
  const [msg, setMsg] = useState("");
  async function alertMe() {
    if (!auth.get()) { setMsg("가격 알림 설정은 로그인 후 이용할 수 있어요."); return; }
    try {
      const r = await api<{ note: string }>("/me/alerts", { method: "POST", body: JSON.stringify({ query, target_price: Number(target) }) });
      setMsg(r.note);
    } catch (e) { setMsg((e as Error).message); }
  }

  if (price.type === "metric") {
    return (
      <section className="card animate-up" aria-label={price.label}>
        <h3 className="text-sm font-semibold text-gray-500">{price.label}</h3>
        <p className="mt-1 text-2xl font-bold">{won(price.value!)}</p>
        <p className="text-xs text-gray-500">범위 {won(price.min!)} ~ {won(price.max!)} · 언급 {price.sample}건 · {price.note}</p>
      </section>
    );
  }
  const hist = price.history ?? [];
  return (
    <section className="card animate-up space-y-3" aria-label="최저가">
      <div className="flex items-end justify-between">
        <div>
          <h3 className="text-sm font-semibold text-gray-500">최저가</h3>
          <p className="text-2xl font-bold">{won(price.lowest!.price)}</p>
          <p className="text-xs text-gray-500">{price.lowest!.mall}</p>
        </div>
        {price.lowest!.url && <a className="btn-ghost" href={price.lowest!.url} target="_blank" rel="noopener noreferrer nofollow">구매처 보기</a>}
      </div>
      {hist.length >= 2 ? <Chart data={hist} /> : <p className="rounded-xl bg-gray-50 p-3 text-xs text-gray-500">가격 추이는 이 상품을 검색할 때마다 기록되며, 2회 이상 쌓이면 그래프가 표시돼요.</p>}
      {price.demo_history && <p className="text-[11px] text-amber-700">※ 데모 가격 데이터입니다.</p>}
      {price.malls && price.malls.length > 1 && (
        <ul className="divide-y divide-gray-100 text-sm">
          {price.malls.map((m) => <li key={m.mall} className="flex justify-between py-1.5"><span>{m.mall}</span><span className="tabular-nums">{won(m.price)}</span></li>)}
        </ul>
      )}
      <div className="flex gap-2">
        <input inputMode="numeric" value={target} onChange={(e) => setTarget(e.target.value.replace(/\D/g, ""))} placeholder="목표 가격(원)" className="min-w-0 flex-1 rounded-xl border border-gray-200 px-3 py-2 text-sm" aria-label="목표 가격" />
        <button className="btn-ghost" disabled={!target} onClick={alertMe}>가격 하락 알림</button>
      </div>
      {msg && <p className="text-xs text-gray-600" role="status">{msg}</p>}
    </section>
  );
}
