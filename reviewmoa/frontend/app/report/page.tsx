"use client";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import ComparePanel from "@/components/ComparePanel";
import DetailPanel from "@/components/DetailPanel";
import PriceWidget from "@/components/PriceWidget";
import SearchBar from "@/components/SearchBar";
import SummaryCard from "@/components/SummaryCard";
import { api, auth, getCompare, getDetail, search } from "@/lib/api";
import type { CategoryKey, Compare, Detail, Report } from "@/lib/types";

function Skeleton() {
  return <div className="space-y-4" aria-busy="true" aria-label="불러오는 중">{[40, 28, 20].map((h) => <div key={h} className="animate-pulse rounded-2xl bg-gray-100" style={{ height: `${h * 4}px` }} />)}
    <p className="text-center text-xs text-gray-400">리뷰를 모으고 분석하는 중이에요… (처음 검색은 몇 초 걸릴 수 있어요)</p></div>;
}

function ReportView() {
  const sp = useSearchParams();
  const q = sp.get("q") ?? "";
  const [forced, setForced] = useState<CategoryKey | undefined>((sp.get("c") as CategoryKey) || undefined);
  const [rep, setRep] = useState<Report | null>(null);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(true);
  const [mode, setMode] = useState<"summary" | "detail" | "compare">("summary");
  const [detail, setDetail] = useState<Detail | null>(null);
  const [compare, setCompare] = useState<Compare | null>(null);
  const [panelBusy, setPanelBusy] = useState(false);
  const [faved, setFaved] = useState(false);

  const load = useCallback(async (refresh = false) => {
    setLoading(true); setErr(""); setDetail(null); setCompare(null); setMode("summary");
    try { setRep(await search(q, forced, refresh)); } catch (e) { setRep(null); setErr((e as Error).message); } finally { setLoading(false); }
  }, [q, forced]);
  useEffect(() => { if (q) load(); }, [load, q]);

  async function open(m: "detail" | "compare") {
    if (!rep) return;
    setMode(m); setPanelBusy(true);
    try {
      if (m === "detail" && !detail) setDetail((await getDetail(rep.id)).detail ?? null);
      if (m === "compare" && !compare) setCompare(await getCompare(rep.id));
    } catch (e) { setErr((e as Error).message); setMode("summary"); } finally { setPanelBusy(false); }
  }
  async function fav() {
    if (!rep) return;
    if (!auth.get()) { setErr("즐겨찾기는 로그인 후 이용할 수 있어요."); return; }
    await api("/me/favorites", { method: "POST", body: JSON.stringify({ query: rep.query, category: rep.category.key }) });
    setFaved(true);
  }

  return (
    <div className="space-y-4">
      <SearchBar key={q} initial={q} category={rep?.category.key} auto={rep?.category.auto} onCategory={(c) => setForced(c)} />
      {loading && <Skeleton />}
      {err && !loading && <div className="card border-red-200 bg-red-50 text-sm text-red-700" role="alert">{err}<button className="ml-3 underline" onClick={() => load()}>다시 시도</button></div>}
      {rep && !loading && (
        <>
          {rep.is_demo && <div className="rounded-xl bg-amber-50 p-3 text-xs text-amber-800" role="note">🧪 <b>데모 데이터</b> — 실제 리뷰가 아닌 합성 데이터입니다. 서버에 네이버 API 키를 설정하면 실제 리뷰로 바뀌어요.</div>}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h1 className="text-xl font-bold">“{rep.query}” 리뷰 리포트</h1>
            <div className="flex gap-2 text-xs">
              <button className="btn-ghost" onClick={fav} disabled={faved}>{faved ? "★ 저장됨" : "☆ 즐겨찾기"}</button>
              <button className="btn-ghost" onClick={() => load(true)} title="캐시를 무시하고 새로 수집">↻ 새로고침</button>
            </div>
          </div>
          {rep.notices.filter((n) => !n.startsWith("데모")).map((n) => <p key={n} className="rounded-xl bg-gray-50 p-2.5 text-xs text-gray-600">ℹ️ {n}</p>)}
          <SummaryCard s={rep.summary} />
          {rep.summary.price && <PriceWidget price={rep.summary.price} query={rep.query} />}
          <div className="flex gap-2" role="tablist">
            <button role="tab" aria-selected={mode === "summary"} className={mode === "summary" ? "btn-primary" : "btn-ghost"} onClick={() => setMode("summary")}>요약만</button>
            <button role="tab" aria-selected={mode === "detail"} className={mode === "detail" ? "btn-primary" : "btn-ghost"} onClick={() => open("detail")}>상세 분석 더보기</button>
            <button role="tab" aria-selected={mode === "compare"} className={mode === "compare" ? "btn-primary" : "btn-ghost"} onClick={() => open("compare")}>유사 항목 비교</button>
          </div>
          {panelBusy && <Skeleton />}
          {!panelBusy && mode === "detail" && detail && <DetailPanel d={detail} />}
          {!panelBusy && mode === "compare" && compare && <ComparePanel c={compare} />}
          <p className="text-[11px] text-gray-400">
            출처: {rep.sources.map((s) => `${s.name} ${s.ok ? s.count + "건" : "응답 없음"}`).join(" · ")} · {rep.from_cache ? "캐시" : "방금 수집"} · {new Date(rep.generated_at).toLocaleString("ko-KR")}
          </p>
        </>
      )}
    </div>
  );
}

export default function Page() {
  return <Suspense fallback={<Skeleton />}><ReportView /></Suspense>;
}
