"use client";
import { useMemo, useState } from "react";
import { toPoints } from "@/lib/format";
import type { Detail } from "@/lib/types";

const SENT = { pos: "긍정", neu: "중립", neg: "부정" } as const;
const SENT_CLS = { pos: "bg-emerald-100 text-emerald-800", neu: "bg-gray-100 text-gray-700", neg: "bg-red-100 text-red-800" } as const;

function Bar({ pos, neu, neg }: { pos: number; neu: number; neg: number }) {
  const t = pos + neu + neg || 1;
  return (
    <div className="flex h-3 overflow-hidden rounded-full bg-gray-100" role="img" aria-label={`긍정 ${pos}, 중립 ${neu}, 부정 ${neg}`}>
      <div className="bg-emerald-500" style={{ width: `${(pos / t) * 100}%` }} />
      <div className="bg-gray-300" style={{ width: `${(neu / t) * 100}%` }} />
      <div className="bg-red-400" style={{ width: `${(neg / t) * 100}%` }} />
    </div>
  );
}

function Timeline({ data }: { data: Detail["sentiment"]["timeline"] }) {
  const W = 320, H = 100;
  if (data.length < 2) return <p className="text-xs text-gray-400">월별 추이를 그리기에 날짜 데이터가 부족해요.</p>;
  const mk = (k: "pos_rate" | "neg_rate") => toPoints([0, 100, ...data.map((d) => d[k])], W, H).pts.slice(2).map((p, i, a) => [W * 0 + 8 + (i * (W - 16)) / (a.length - 1), p[1]].join(",")).join(" ");
  return (
    <figure>
      <svg viewBox={`0 0 ${W} ${H}`} className="h-28 w-full" role="img" aria-label="월별 긍정·부정 비율 추이">
        <polyline points={mk("pos_rate")} fill="none" stroke="#10b981" strokeWidth="2" strokeLinejoin="round" />
        <polyline points={mk("neg_rate")} fill="none" stroke="#f87171" strokeWidth="2" strokeLinejoin="round" />
      </svg>
      <figcaption className="flex justify-between text-[11px] text-gray-500"><span>{data[0].month}</span><span><b className="text-emerald-600">━</b> 긍정% <b className="text-red-400">━</b> 부정%</span><span>{data[data.length - 1].month}</span></figcaption>
    </figure>
  );
}

export default function DetailPanel({ d }: { d: Detail }) {
  const [showSuspect, setShowSuspect] = useState(true);
  const [src, setSrc] = useState("전체");
  const sources = useMemo(() => ["전체", ...Array.from(new Set(d.reviews.map((r) => r.source)))], [d]);
  const rows = d.reviews.filter((r) => (src === "전체" || r.source === src) && (showSuspect || !r.suspect));
  const o = d.sentiment.overall;
  return (
    <div className="space-y-4 animate-up">
      <section className="card space-y-4">
        <h3 className="font-semibold">감성 분석</h3>
        <div><div className="mb-1 flex justify-between text-xs text-gray-500"><span>전체 (신뢰 리뷰 {o.pos + o.neu + o.neg}건)</span><span>긍정 {o.pos} · 중립 {o.neu} · 부정 {o.neg}</span></div><Bar {...o} /></div>
        <div className="space-y-2">{d.sentiment.by_source.map((s) => (
          <div key={s.source}><div className="mb-1 flex justify-between text-xs text-gray-500"><span>{s.source}</span><span>{s.count}건</span></div><Bar {...s} /></div>
        ))}</div>
        <Timeline data={d.sentiment.timeline} />
      </section>

      <section className="card space-y-3">
        <h3 className="font-semibold">출처별 대표 리뷰</h3>
        {Object.entries(d.quotes).map(([s, qs]) => (
          <div key={s}>
            <h4 className="mb-1 text-xs font-semibold text-gray-500">{s}</h4>
            <ul className="space-y-1.5">{qs.map((q, i) => (
              <li key={i} className="rounded-xl bg-gray-50 p-3 text-sm">
                <span className={`mr-2 rounded px-1.5 py-0.5 text-[11px] ${SENT_CLS[q.sentiment as keyof typeof SENT_CLS] ?? ""}`}>{SENT[q.sentiment as keyof typeof SENT] ?? ""}</span>
                {q.text}
                <div className="mt-1 text-[11px] text-gray-400">{[q.author, q.date].filter(Boolean).join(" · ")} {q.url.startsWith("http") && !q.url.includes("example.invalid") && <a className="text-brand underline" href={q.url} target="_blank" rel="noopener noreferrer nofollow">원문</a>}</div>
              </li>
            ))}</ul>
          </div>
        ))}
      </section>

      <section className="card space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-semibold">원본 리뷰 전체 ({rows.length}건)</h3>
          <label className="flex items-center gap-1.5 text-xs text-gray-600"><input type="checkbox" checked={showSuspect} onChange={(e) => setShowSuspect(e.target.checked)} /> 의심 리뷰 포함</label>
        </div>
        <div className="flex flex-wrap gap-1.5">{sources.map((s) => <button key={s} onClick={() => setSrc(s)} className={`rounded-full border px-2.5 py-1 text-xs ${s === src ? "border-brand bg-brand text-white" : "border-gray-200"}`}>{s}</button>)}</div>
        <ul className="max-h-[32rem] space-y-1.5 overflow-y-auto pr-1">{rows.map((r) => (
          <li key={r.id} className={`rounded-xl border p-3 text-sm ${r.suspect ? "border-red-200 bg-red-50/50" : "border-gray-100"}`}>
            <p>{r.text}</p>
            <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-gray-500">
              <span>{r.source}</span>{r.rating != null && <span>★{r.rating}</span>}{r.date && <span>{r.date}</span>}
              <span className="rounded bg-white px-1.5 py-0.5 ring-1 ring-gray-200">신뢰 {r.trust}</span>
              {r.flags.map((f) => <span key={f} className="rounded bg-red-100 px-1.5 py-0.5 text-red-700">{f}</span>)}
            </div>
          </li>
        ))}</ul>
      </section>
    </div>
  );
}
