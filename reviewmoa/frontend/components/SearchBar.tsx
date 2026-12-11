"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { CATEGORY_LABEL, type CategoryKey } from "@/lib/types";

export default function SearchBar({ initial = "", category, auto, onCategory }: {
  initial?: string; category?: CategoryKey; auto?: boolean; onCategory?: (c: CategoryKey) => void;
}) {
  const router = useRouter();
  const [q, setQ] = useState(initial);
  return (
    <div>
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (q.trim()) router.push(`/report?q=${encodeURIComponent(q.trim())}`); }} role="search">
        <div className="relative flex-1">
          <input value={q} onChange={(e) => setQ(e.target.value)} maxLength={100} autoFocus={!initial}
            placeholder="맛집, 제품, 영화 무엇이든 검색해 보세요"
            className="w-full rounded-2xl border border-gray-200 bg-white py-3 pl-4 pr-28 text-base shadow-sm outline-none transition focus:border-brand focus:ring-4 focus:ring-blue-100" aria-label="검색어" />
          {category && (
            <span className="absolute right-3 top-1/2 -translate-y-1/2 rounded-full bg-brand-soft px-2.5 py-1 text-xs font-medium text-brand" title={auto ? "AI가 자동 판단한 카테고리" : "직접 보정한 카테고리"}>
              {CATEGORY_LABEL[category]}{auto ? " · 자동" : ""}
            </span>
          )}
        </div>
        <button className="btn-primary px-5" type="submit">검색</button>
      </form>
      {category && onCategory && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-gray-500">
          <span>카테고리가 다른가요?</span>
          {(Object.keys(CATEGORY_LABEL) as CategoryKey[]).map((k) => (
            <button key={k} onClick={() => onCategory(k)} aria-pressed={k === category}
              className={`rounded-full border px-2.5 py-1 transition ${k === category ? "border-brand bg-brand text-white" : "border-gray-200 hover:bg-gray-50"}`}>
              {CATEGORY_LABEL[k]}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
