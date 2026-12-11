"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import SearchBar from "@/components/SearchBar";
import { api, auth } from "@/lib/api";

const EXAMPLES = ["에어팟 프로", "성수동 파스타 맛집", "오펜하이머 영화", "강남 피부과", "다이슨 청소기"];

export default function Home() {
  const [hist, setHist] = useState<{ id: number; query: string }[]>([]);
  useEffect(() => {
    if (auth.get()) api<{ id: number; query: string }[]>("/me/history").then((h) => setHist(h.slice(0, 6))).catch(() => {});
  }, []);
  return (
    <div className="mx-auto max-w-2xl pt-10 sm:pt-20">
      <h1 className="text-center text-3xl font-bold leading-tight tracking-tight sm:text-4xl">검색 한 번으로<br />모든 리뷰를 <span className="text-brand">한눈에</span></h1>
      <p className="mt-3 text-center text-sm text-gray-500">블로그·쇼핑몰·지도에 흩어진 리뷰를 모아 요약부터 가격 비교까지</p>
      <div className="mt-8"><SearchBar /></div>
      <div className="mt-4 flex flex-wrap justify-center gap-2">
        {EXAMPLES.map((e) => <Link key={e} href={`/report?q=${encodeURIComponent(e)}`} className="rounded-full border border-gray-200 px-3 py-1.5 text-xs text-gray-600 hover:bg-gray-50">{e}</Link>)}
      </div>
      {hist.length > 0 && (
        <div className="mt-10"><h2 className="mb-2 text-xs font-semibold text-gray-500">최근 검색</h2>
          <div className="flex flex-wrap gap-2">{hist.map((h) => <Link key={h.id} href={`/report?q=${encodeURIComponent(h.query)}`} className="rounded-full bg-gray-100 px-3 py-1.5 text-xs">{h.query}</Link>)}</div></div>
      )}
    </div>
  );
}
