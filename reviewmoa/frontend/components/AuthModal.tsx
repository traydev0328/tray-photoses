"use client";
import { useState } from "react";
import { api, auth } from "@/lib/api";

export default function AuthModal({ onClose, onDone }: { onClose: () => void; onDone: (email: string) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [pw, setPw] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErr("");
    try {
      const r = await api<{ token: string; email: string }>(`/auth/${mode}`, { method: "POST", body: JSON.stringify({ email, password: pw }) });
      auth.set(r.token, r.email);
      onDone(r.email);
    } catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  }

  return (
    <div className="fixed inset-0 z-30 flex items-end justify-center bg-black/30 p-4 sm:items-center" onClick={onClose} role="dialog" aria-modal="true">
      <form onSubmit={submit} onClick={(e) => e.stopPropagation()} className="card w-full max-w-sm animate-up space-y-3 shadow-xl">
        <h2 className="text-lg font-bold">{mode === "login" ? "로그인" : "회원가입"}</h2>
        <p className="text-xs text-gray-500">로그인하지 않아도 모든 검색·리포트를 이용할 수 있어요. 로그인하면 즐겨찾기·가격 알림 설정·검색 기록이 저장됩니다.</p>
        <input className="w-full rounded-xl border border-gray-200 px-3 py-2 text-sm" type="email" required placeholder="이메일" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
        <input className="w-full rounded-xl border border-gray-200 px-3 py-2 text-sm" type="password" required minLength={8} placeholder="비밀번호 (8자 이상)" value={pw} onChange={(e) => setPw(e.target.value)} autoComplete={mode === "login" ? "current-password" : "new-password"} />
        {err && <p className="text-sm text-red-600" role="alert">{err}</p>}
        <button className="btn-primary w-full" disabled={busy}>{busy ? "처리 중…" : mode === "login" ? "로그인" : "가입하기"}</button>
        <button type="button" className="w-full text-xs text-gray-500 hover:text-ink" onClick={() => setMode(mode === "login" ? "register" : "login")}>
          {mode === "login" ? "계정이 없으신가요? 회원가입" : "이미 계정이 있어요 → 로그인"}
        </button>
      </form>
    </div>
  );
}
