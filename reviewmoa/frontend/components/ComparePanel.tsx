import { won } from "@/lib/format";
import type { Compare } from "@/lib/types";

export default function ComparePanel({ c }: { c: Compare }) {
  if (c.rows.length < 2) return <p className="card text-sm text-gray-500 animate-up">{c.note}</p>;
  const price = c.rows.find((r) => r.price)?.price?.label;
  return (
    <section className="card animate-up overflow-x-auto" aria-label="비교표">
      <table className="w-full min-w-[34rem] text-sm">
        <thead><tr className="text-left text-xs text-gray-500">
          <th className="py-2 pr-3 font-medium">대상</th><th className="pr-3 font-medium">평점</th><th className="pr-3 font-medium">긍정</th><th className="pr-3 font-medium">신뢰도</th>
          <th className="pr-3 font-medium">장점</th><th className="pr-3 font-medium">단점</th>{price && <th className="font-medium">{price}</th>}
        </tr></thead>
        <tbody className="divide-y divide-gray-100">{c.rows.map((r) => (
          <tr key={r.name} className={r.is_base ? "bg-brand-soft/60 font-medium" : ""}>
            <td className="py-2 pr-3">{r.name}{r.is_base && <span className="ml-1 text-[11px] text-brand">검색 대상</span>}</td>
            <td className="pr-3 tabular-nums">{r.rating.toFixed(1)}</td><td className="pr-3 tabular-nums">{r.positive_pct}%</td><td className="pr-3 tabular-nums">{Math.round(r.trust)}</td>
            <td className="pr-3">{r.top_pro ?? "-"}</td><td className="pr-3">{r.top_con ?? "-"}</td>
            {price && <td className="tabular-nums">{r.price ? won(r.price.value) : "-"}</td>}
          </tr>
        ))}</tbody>
      </table>
      <p className="mt-2 text-[11px] text-gray-500">{c.note}{c.skipped.length > 0 && ` · 수집 실패: ${c.skipped.join(", ")}`}</p>
    </section>
  );
}
