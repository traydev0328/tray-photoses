import { ratingLabel, trustTone } from "@/lib/format";
import type { Item, Summary } from "@/lib/types";

function Stars({ v }: { v: number }) {
  return (
    <span aria-hidden className="relative inline-block text-lg leading-none text-gray-200">
      ★★★★★
      <span className="absolute left-0 top-0 overflow-hidden whitespace-nowrap text-amber-400" style={{ width: `${(v / 5) * 100}%` }}>★★★★★</span>
    </span>
  );
}

function List({ title, items, tone }: { title: string; items: Item[]; tone: "pos" | "neg" }) {
  return (
    <div>
      <h3 className={`mb-2 text-sm font-semibold ${tone === "pos" ? "text-emerald-700" : "text-red-700"}`}>{title}</h3>
      {items.length === 0 ? <p className="text-sm text-gray-400">뚜렷한 항목이 없어요</p> : (
        <ol className="space-y-2">
          {items.map((it, i) => (
            <li key={i} className={`rounded-xl p-3 text-sm ${tone === "pos" ? "bg-emerald-50" : "bg-red-50"}`}>
              <div className="font-medium">{i + 1}. {it.title}{it.count ? <span className="ml-1 text-xs font-normal text-gray-500">({it.count}건)</span> : null}</div>
              {it.evidence && <p className="mt-0.5 line-clamp-2 text-xs text-gray-600">“{it.evidence}”</p>}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

export default function SummaryCard({ s }: { s: Summary }) {
  const tone = trustTone(s.trust.score);
  return (
    <section className="card animate-up space-y-5" aria-label="요약">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <div>
          <div className="flex items-baseline gap-2">
            <span className="text-4xl font-bold tabular-nums">{s.rating.value.toFixed(1)}</span>
            <span className="text-sm text-gray-500">/ 5 · {ratingLabel(s.rating.value)}</span>
          </div>
          <Stars v={s.rating.value} />
          <p className="mt-1 text-[11px] text-gray-500">
            {s.rating.basis === "reviews" ? `평점 있는 리뷰 ${s.rating.count}건 기준` : `평점 데이터가 부족해 감성 분석으로 추정 (${s.rating.count}건)`}
            {s.rating.raw_value != null && ` · 필터 전 ${s.rating.raw_value.toFixed(1)}`}
          </p>
        </div>
        <div className={`rounded-xl px-3 py-2 text-sm ${tone.cls}`} title={s.trust.reason}>
          <div className="font-semibold">신뢰도 {Math.round(s.trust.score)}점 · {tone.label}</div>
          <div className="text-[11px] opacity-80">의심 리뷰 {s.trust.suspect_count}/{s.trust.total}건 · {s.trust.method === "hybrid" ? "통계+AI" : "통계 기반"}</div>
        </div>
      </div>
      <p className="text-base font-medium leading-relaxed">{s.one_line}</p>
      <div className="grid gap-4 sm:grid-cols-2">
        <List title="장점 Top 3" items={s.pros} tone="pos" />
        <List title="단점 Top 3" items={s.cons} tone="neg" />
      </div>
      {s.keywords.length > 0 && (
        <div>
          <h3 className="mb-2 text-sm font-semibold text-gray-500">핵심 키워드</h3>
          <div className="flex flex-wrap gap-1.5">{s.keywords.map((k) => <span key={k.word} className="rounded-full bg-gray-100 px-2.5 py-1 text-xs">#{k.word}</span>)}</div>
        </div>
      )}
    </section>
  );
}
