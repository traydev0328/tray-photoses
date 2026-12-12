/* 자막 렌더러: 스타일(JSON) → CSS 변수, 글자 전환 애니메이션, 자동 축소. overlay / settings 공용. */
(function () {
  const FALLBACK = "Pretendard,'Noto Sans KR','Malgun Gothic',sans-serif";
  function rgba(hex, a) {
    const n = parseInt(hex.slice(1), 16);
    return `rgba(${n >> 16 & 255},${n >> 8 & 255},${n & 255},${a})`;
  }
  class Caption {
    constructor(root) {
      this.root = root;
      root.classList.add("cap-root");
      root.innerHTML = '<div class="cap-box off"><div class="cap-accent"></div><div class="cap-inner">' +
        '<div class="cap-text"></div><div class="cap-next"></div></div></div>';
      this.box = root.firstChild;
      this.textEl = root.querySelector(".cap-text");
      this.nextEl = root.querySelector(".cap-next");
      this.style = null; this.shown = ""; this.next = ""; this.hidden = false; this.timer = 0; this.raf = 0;
      this.w = 0; this.h = 0; this.fitCache = new Map(); this.deck = []; this.pre = 0;
      this.ro = new ResizeObserver(() => this.measure());
      this.ro.observe(root);
      this.measure();
      if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => { if (this.deck.length) this.prerender(); });
    }
    measure() {
      const w = this.root.clientWidth, h = this.root.clientHeight;
      if (!w || !h) return;
      this.w = w; this.h = h;
      const st = this.root.style;
      st.setProperty("--vw", w / 100 + "px"); st.setProperty("--vh", h / 100 + "px");
      st.setProperty("--px", w / 1920 + "px");
      if (this.style) this.setStyle(this.style);   // px 기반 값 재계산
    }

    setStyle(s) {
      this.style = s; this.fitCache.clear();
      const r = this.root, st = r.style, px = (this.w || 1920) / 1920, vw = (this.w || 1920) / 100, vh = (this.h || 1080) / 100;
      const set = (k, v) => st.setProperty(k, v);
      const fit = s.mode === "fit";
      r.dataset.pos = s.position; r.dataset.next = s.show_next ? "1" : "0";
      r.style.justifyContent = s.position === "top" ? "flex-start" : s.position === "center" ? "center" : "flex-end";
      r.style.paddingTop = s.position === "top" ? s.offset_vh * vh + "px" : "0";
      r.style.paddingBottom = s.position === "bottom" ? s.offset_vh * vh + "px" : "0";
      const side = (fit || s.width_vw < 100) && s.align !== "center" ? 3 * vw + "px" : "0";
      r.style.alignItems = fit || s.width_vw < 100
        ? (s.align === "left" ? "flex-start" : s.align === "right" ? "flex-end" : "center") : "stretch";
      r.style.paddingLeft = s.align === "left" ? side : "0"; r.style.paddingRight = s.align === "right" ? side : "0";
      set("--c-w", fit ? "fit-content" : s.width_vw + "%");
      this.box.style.maxWidth = s.width_vw + "%";
      set("--c-bg", this.bg(s));
      set("--c-bw", s.border_px * px + "px"); set("--c-bc", rgba(s.border_color, s.border_opacity));
      set("--c-r", s.radius_vw * vw + "px"); set("--c-minh", s.min_height_vh * vh + "px");
      set("--c-blur", s.blur_px > 0 ? `blur(${s.blur_px * px}px)` : "none");
      set("--c-acc", s.accent_px * px + "px"); set("--c-accc", s.accent_color);
      set("--c-px", s.pad_x_vw * vw + "px"); set("--c-py", s.pad_y_vh * vh + "px");
      set("--c-ff", s.font_family + "," + FALLBACK); set("--c-fs", s.font_size_vw); set("--c-fw", s.font_weight);
      set("--c-tc", s.text_color); set("--c-lh", s.line_height); set("--c-ls", s.letter_spacing_em + "em");
      set("--c-ta", s.align); set("--c-nr", s.next_size_ratio); set("--c-no", s.next_opacity);
      set("--c-ts", this.shadow(s, px));
      set("--ad", s.anim === "none" ? "0s" : s.anim_ms + "ms"); set("--slide", 2.4 * vh + "px");
      this.box.dataset.a = this.textEl.dataset.a = s.anim;
      this.fit();
      if (this.deck.length) this.prerender();           // 스타일/크기가 바뀌면 미리 렌더링을 다시
    }
    bg(s) {
      if (s.bg_opacity <= 0) return "transparent";
      if (s.bg_gradient) {
        const dir = s.position === "top" ? "to bottom" : "to top";
        return `linear-gradient(${dir},${rgba(s.bg_color, s.bg_opacity)} 0%,${rgba(s.bg_color, s.bg_opacity * .6)} 55%,${rgba(s.bg_color, 0)} 100%)`;
      }
      return rgba(s.bg_color, s.bg_opacity);
    }
    shadow(s, px) {
      const parts = [];
      if (s.stroke_px > 0) {                       // 외곽선: 16방향 그림자 (모든 브라우저/OBS 호환)
        const r = s.stroke_px * px;
        for (let i = 0; i < 16; i++) { const a = i * Math.PI / 8; parts.push(`${(Math.cos(a) * r).toFixed(2)}px ${(Math.sin(a) * r).toFixed(2)}px 0 ${s.stroke_color}`); }
      }
      if (s.glow_px > 0) parts.push(`0 0 ${s.glow_px * px}px ${s.glow_color}`, `0 0 ${s.glow_px * px * 2}px ${rgba(s.glow_color, .6)}`);
      if (s.shadow_opacity > 0) parts.push(`0 ${s.shadow_y_px * px}px ${s.shadow_blur_px * px}px ${rgba(s.shadow_color, s.shadow_opacity)}`);
      return parts.length ? parts.join(",") : "none";
    }
    availH() { const s = this.style, vh = this.h / 100; return s.max_height_vh * vh - 2 * s.pad_y_vh * vh - s.border_px * 2; }
    calcScale(textEl, nextEl, avail) {            // 박스 최대 높이를 넘으면 글자를 줄일 배율 (측정 1~3회)
      const s = this.style, st = textEl.closest(".cap-root").style; let scale = 1;
      st.setProperty("--scale", "1");
      for (let i = 0; i < 3; i++) {
        const need = textEl.scrollHeight + (nextEl.classList.contains("has") && s.show_next ? nextEl.offsetHeight : 0);
        if (need <= avail + 1 || scale <= s.min_scale) break;
        scale = Math.max(s.min_scale, scale * avail / need * .98);
        st.setProperty("--scale", scale.toFixed(3));
      }
      return scale;
    }
    fitKey() { return this.shown + "\u0001" + (this.style && this.style.show_next ? this.next : ""); }
    fit() {
      const s = this.style; if (!s || !this.h) return;
      cancelAnimationFrame(this.raf);
      const st = this.root.style;
      if (!s.auto_shrink || !this.shown) { st.setProperty("--scale", "1"); return; }
      const hit = this.fitCache.get(this.fitKey());          // 미리 렌더링해 둔 결과가 있으면 측정 없이 즉시 적용
      if (hit !== undefined) { st.setProperty("--scale", hit.toFixed(3)); return; }
      this.raf = requestAnimationFrame(() => {
        const sc = this.calcScale(this.textEl, this.nextEl, this.availH());
        if (this.fitCache.size > 600) this.fitCache.clear();
        this.fitCache.set(this.fitKey(), sc);
      });
    }
    // PPT 전체 가사를 받으면 모든 슬라이드의 자동 축소 배율을 미리 계산해 둔다 (화면에 보이지 않는 복제본에서, 짧게 나눠서)
    prerender(slides) {
      if (slides) this.deck = slides;
      clearTimeout(this.pre); this.pre = setTimeout(() => this._prerender(), 120);
    }
    _prerender() {
      const s = this.style, deck = this.deck;
      this.fitCache.clear();
      if (!s || !this.h || !deck.length || !s.auto_shrink) return;
      const r = this.root.getBoundingClientRect();
      const p = document.createElement("div");
      p.className = this.root.className; p.style.cssText = this.root.style.cssText;
      p.style.cssText += `;position:fixed;left:${r.left}px;top:${r.top}px;width:${r.width}px;height:${r.height}px;visibility:hidden;pointer-events:none;z-index:-1`;
      p.innerHTML = this.root.innerHTML;
      document.body.appendChild(p);
      const pb = p.querySelector(".cap-box"), pt = p.querySelector(".cap-text"), pn = p.querySelector(".cap-next");
      pb.classList.remove("off"); pt.classList.remove("out");
      const avail = this.availH(), showNext = !!s.show_next;
      let i = 0;
      const run = () => {
        if (!p.isConnected) return;
        const t_end = performance.now() + 8;
        while (i < deck.length && performance.now() < t_end) {
          const t = deck[i] || "", n = showNext ? (deck[i + 1] || "") : "";
          const k = t + "\u0001" + n;
          if (t && !this.fitCache.has(k)) {
            pt.textContent = t; pn.textContent = n; pn.classList.toggle("has", !!n);
            this.fitCache.set(k, this.calcScale(pt, pn, avail));
          }
          i++;
        }
        if (i < deck.length) this.pre = setTimeout(run, 0); else p.remove();
      };
      run();
    }
    update(text, next, hidden) {
      text = text || ""; next = next || "";
      if (next !== this.next) {
        this.next = next; this.nextEl.textContent = next; this.nextEl.classList.toggle("has", !!next);
      }
      this.hidden = !!hidden;
      if (text !== this.shown) this.swap(text); else this.fit();
      this.box.classList.toggle("off", this.hidden || !this.shown);
    }
    swap(t) {
      // 새 글자는 기다리지 않고 즉시 바꾸고, 투명한 상태에서 부드럽게 나타나게 한다 (예전: 이전 글자가 사라질 때까지 anim_ms/2 지연)
      clearTimeout(this.timer);
      const was = this.shown, el = this.textEl;
      this.shown = t; el.textContent = t;
      this.box.classList.toggle("off", this.hidden || !t);
      this.fit();
      if (was && t && this.style && this.style.anim !== "none" && this.style.anim_ms > 0) {
        el.style.transition = "none"; el.classList.add("out");
        void el.offsetWidth;                         // 강제 리플로: 시작 상태를 확정
        el.style.transition = ""; el.classList.remove("out");
      }
    }
  }
  window.Caption = Caption;
})();
