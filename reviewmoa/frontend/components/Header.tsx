"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { auth } from "@/lib/api";
import AuthModal from "./AuthModal";

export default function Header() {
  const [email, setEmail] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => { setEmail(auth.email()); }, []);
  return (
    <>
    <header className="sticky top-0 z-20 border-b border-gray-100 bg-white/90 backdrop-blur">
      <div className="mx-auto flex h-14 max-w-4xl items-center justify-between px-4">
        <Link href="/" className="text-lg font-bold tracking-tight">리뷰<span className="text-brand">모아</span></Link>
        <nav className="flex items-center gap-2 text-sm">
          {email ? (
            <>
              <Link href="/me" className="btn-ghost">내 보관함</Link>
              <button className="text-gray-500 hover:text-ink" onClick={() => { auth.clear(); setEmail(null); location.href = "/"; }}>로그아웃</button>
            </>
          ) : (
            <button className="btn-ghost" onClick={() => setOpen(true)}>로그인</button>
          )}
        </nav>
      </div>
    </header>
    {/* header 의 backdrop-filter 는 fixed 자손의 기준 박스가 되므로 모달은 header 밖에 둔다 */}
    {open && <AuthModal onClose={() => setOpen(false)} onDone={(e) => { setEmail(e); setOpen(false); location.reload(); }} />}
    </>
  );
}
